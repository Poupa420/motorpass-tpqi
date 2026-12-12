"""D-104 / D-210 — no-load sweep wizard, headless (no rig)."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")

from app.noload_sweep import sweep_steps  # noqa: E402
from app.power_analysis import r_hot  # noqa: E402
from app.ui.noload_sweep_wizard import (  # noqa: E402
    NoLoadSweepWizard,
    SweepFrame,
    synthetic_slow_source,
)


def _wiz(tmp_path, calls=None, trips=None, ceiling=230.0, hold=20.0):
    calls = [] if calls is None else calls
    return NoLoadSweepWizard(
        tmp_path, "TEST", v_ceiling=ceiling, v_rated=230.0, r_cold_ohm=2.0, r_cold_temp_c=20.0,
        insulation_class="F", slow_source=synthetic_slow_source(ceiling, 3.0, 200.0),
        energise=lambda: calls.append("M1") or True, de_energise=lambda: calls.append("M0") or True,
        trip=(trips.append if trips is not None else None), min_hold_s=hold)


def _nl(v, p_fw=25.0, k=0.003, r=2.0, i0=0.013):
    i = i0 * v
    return i, p_fw + k * v * v + i * i * r_hot(r, 30.0, 20.0)


def test_steps_follow_the_ceiling(qapp, tmp_path):
    wiz = _wiz(tmp_path, ceiling=228.4)
    assert wiz._steps == sweep_steps(228.4) and wiz._steps[0] == 228.4
    assert wiz._stack.count() == len(wiz._steps) + 1


def test_end_to_end_strict_bound_and_split(qapp, tmp_path):
    calls: list[str] = []
    wiz = _wiz(tmp_path, calls)
    for k, v in enumerate(wiz._steps):
        i, p = _nl(v)
        wiz._slow = synthetic_slow_source(v, i, p)
        wiz._run_step(k)
    assert len(wiz._points) == len(wiz._steps) and calls == ["M1", "M0"]
    wiz._finalise()
    d = json.loads((tmp_path / "noload_sweep.json").read_text())
    sep = d["separation"]
    assert sep["p_fw_status"] == "RESOLVED" and abs(sep["p_fw_w"] - 25.0) < 1.0
    assert sep["headline_lower_bound_w"] < sep["rotational_best_w"] < sep["p_in_top_w"]
    assert d["intercept_w"] == sep["p_fw_w"]


def test_point_not_captured_before_the_hold(qapp, tmp_path):
    wiz = _wiz(tmp_path, hold=20.0)
    def short(duration_s):            # 15 s of perfectly steady data, then the source ends
        for k in range(75):
            yield SweepFrame(t_s=0.2 * k, V=230.0, I=3.0, P=200.0)
    wiz._slow = short
    wiz._run_step(0)
    assert wiz._points == [] and len(wiz._rejected) == 1


def test_voltage_above_ceiling_trips_and_latches(qapp, tmp_path):
    calls, trips = [], []
    wiz = _wiz(tmp_path, calls, trips)
    wiz._slow = synthetic_slow_source(236.0, 3.0, 200.0)
    wiz._run_step(0)
    assert trips and "above the ceiling" in trips[0] and calls == ["M1", "M0"]
    assert wiz._points == [] and wiz._end_reason.startswith("TRIP")


def test_current_rise_ends_the_sweep_without_a_trip(qapp, tmp_path):
    calls, trips = [], []
    wiz = _wiz(tmp_path, calls, trips)
    wiz._slow = synthetic_slow_source(230.0, 3.0, 220.0); wiz._run_step(0)
    wiz._slow = synthetic_slow_source(220.0, 3.3, 215.0); wiz._run_step(1)     # +10 % → stop point
    assert trips == [] and "minimum-current" in wiz._end_reason and calls == ["M1", "M0"]
    assert len(wiz._points) == 1 and wiz._fit_btn.isEnabled()


def test_never_overwrites_an_earlier_sweep(qapp, tmp_path):
    (tmp_path / "noload_sweep.json").write_text("{}")
    wiz = _wiz(tmp_path)
    wiz._slow = synthetic_slow_source(230.0, 3.0, 200.0); wiz._run_step(0)
    wiz._finalise()
    assert list(tmp_path.glob("noload_sweep.pre_*.json"))


REC = Path.home() / "Desktop/TPQI_Data/data/24102026#2/raw_operational.csv"


@pytest.mark.skipif(not REC.exists(), reason="recorded motor data not on this machine")
def test_replay_of_a_recorded_run_captures_one_point(qapp, tmp_path):
    """Dry run against real recorded serial data (D-210): a direct-mains run is one
    sweep point at the mains voltage; the hold and steady rules must accept it."""
    rows = [r for r in csv.DictReader(REC.open()) if r["I"] not in ("", "nan")]

    def src(duration_s):
        for r in rows:
            yield SweepFrame(t_s=float(r["t_s"]), V=float(r["V"]), I=float(r["I"]), P=float(r["P"]),
                             T=(float(r["T_fan"]), float(r["T_shaft"]), float(r["T_cable"])))
    wiz = _wiz(tmp_path, ceiling=max(float(r["V"]) for r in rows))
    wiz._slow = src
    wiz._run_step(0)
    assert len(wiz._points) == 1 and wiz._points[0].i > 0
