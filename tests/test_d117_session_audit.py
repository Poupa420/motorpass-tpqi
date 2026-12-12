"""D-117: session_audit.py on tomorrow's data format.

Motors #1/#2 only exercise the legacy paths. This builds a D-112/D-116/D-117
session with the app's own writers (RawLogger, MotorFolder, the Ctrl+R
reference header), audits it clean, then injects one defect at a time.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.config import KKTC_TZ
from app.corrections import CtCalibration, correct_current, correct_power
from app.raw_logger import RawLogger
from app.storage import MotorFolder, MotorId
from app.validator import AgeSample, SlowSample

CAL = CtCalibration(n_loops=1, a=1.02, b=0.0, unit_label="PZEM-100A #2", pzem_a_is_raw=True,
                    clamp_position="single_conductor",
                    clamp_readings=[{"pzem_a": x, "clamp_a": 1.02 * x, "n_loops": 1} for x in (1, 3, 8)])
NOLOAD_HDR = ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable", "state"]


def _audit_mod():
    if "session_audit" not in sys.modules:
        p = Path(__file__).resolve().parents[1] / "scripts" / "session_audit.py"
        spec = importlib.util.spec_from_file_location("session_audit", p)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules["session_audit"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["session_audit"]


def _session(base: Path, i_age=400, clamp_err=0.01, dup=False, dup_millis=False):
    """60 s no-load at 5 Hz through the real writers. Returns the motor dir."""
    from app.main import MainWindow
    mf = MotorFolder(base, MotorId.parse("24102026#9"))
    mf.log("Session opened (synthetic D-117 test)")
    raw = RawLogger(base)
    t0 = datetime.now(KKTC_TZ)
    if dup_millis:                  # an earlier app run today reused millis 30_000 (D-140)
        raw._now = lambda: (t0 - timedelta(hours=1)).isoformat(timespec="milliseconds")
        raw.write_slow(SlowSample(230.0, 7.777, 500.0, 0.3, 50.0, 30.0, 31.0, 32.0, 24.0), 30_000,
                       AgeSample(300, 300, 300, 300, 300))
    rows, refs = [], []
    for k in range(300):
        stamp = (t0 + timedelta(seconds=0.2 * k)).isoformat(timespec="milliseconds")
        raw._now = lambda stamp=stamp: stamp        # live stream: one sample per 0.2 s
        s = SlowSample(V=230.0 + (k % 7) * 0.1, I_pzem=3.0 + (k % 5) * 0.004, P=0.0, PF=0.25 + (k % 2) * 0.01,
                       HZ=50.0, T_fan=30 + k // 5 * 0.25, T_shaft=31.0, T_cable=32.0, TAMB=24.0)
        s.P = round(s.V * s.I_pzem * s.PF, 1)
        millis = 10_000 + 200 * k
        raw.write_slow(s, millis, AgeSample(300, i_age if k > 50 else 300, 500, 700, 900))
        rows.append([0.2 * k, s.V, correct_current(s.I_pzem, CAL), correct_power(s.P, CAL), s.PF,
                     s.T_fan, s.T_shaft, s.T_cable, "steady" if k > 20 else "settling"])
        if k in (100, 200, 280):
            now = stamp
            i_true = round(correct_current(s.I_pzem, CAL), 4)
            refs.append([now, now, millis, "HOT_NOLOAD", round(i_true * (1 + clamp_err), 3),
                         "single_conductor", s.I_pzem, i_age, i_true, s.V, s.P, s.PF,
                         CAL.unit_label, CAL.n_loops, CAL.a, CAL.b, ""])
    raw.close()
    mf.append_csv("raw_noload.csv", NOLOAD_HDR, rows)
    if dup:                                   # the E-stop re-flush pattern
        mf.append_csv("raw_noload.csv", NOLOAD_HDR, rows)
    mf.append_csv("reference_readings.csv", MainWindow.REF_HEADER, refs)
    from app.heating_reference import compute_heating_report
    h = compute_heating_report("noload", rows[-1][0] - rows[0][0], rows[0][5], rows[-1][5],
                               rows[0][6], rows[-1][6], rows[0][7], rows[-1][7], 24.0, 24.0)
    mf.write_json("heating_noload.json", h.as_dict())          # current key scheme (dT_t_fan_c …)
    first = next(k for k, r in enumerate(rows) if r[8] == "steady")
    win = sorted(r[2] for r in rows[:first + 1] if r[0] > rows[first][0] - 4.0)
    mf.write_json("tpqi.json", {"inputs": {"I_NL_A": win[len(win) // 2]}})   # live-capture definition
    mf.write_json("calibration_used.json", {"history": [
        {"calibration": asdict(CAL), "refused": None, "applied_from": "2026-10-24T09:00:00+03:00"}]})
    mf.close()
    return mf.base


def _verdicts(motor_dir: Path) -> dict[str, str]:
    a = _audit_mod().Audit(motor_dir, 3.0)
    a.run()
    assert (motor_dir / "AUDIT.md").exists()
    return {c.name: c.verdict for c in a.checks}


def test_clean_d112_session_passes(tmp_path):
    v = _verdicts(_session(tmp_path))
    for name in ("Rows & timestamps: raw_noload.csv", "Per-field ages / held channels",
                 "Calibration applied: raw_noload.csv", "Clamp reference readings vs PZEM",
                 "Schema: raw_noload.csv", "Schema: reference_readings.csv",
                 "No-load steady flag sanity", "Recompute: I_NL", "Recompute: heating_noload.json"):
        assert v[name] == "PASS", (name, v)


def test_reference_join_survives_repeated_millis(tmp_path):
    assert _verdicts(_session(tmp_path, dup_millis=True))["Clamp reference readings vs PZEM"] == "PASS"


@pytest.mark.parametrize("kw,check", [
    (dict(dup=True), "Rows & timestamps: raw_noload.csv"),
    (dict(i_age=5000), "Per-field ages / held channels"),
    (dict(clamp_err=0.10), "Clamp reference readings vs PZEM"),
])
def test_each_defect_is_caught(tmp_path, kw, check):
    assert _verdicts(_session(tmp_path, **kw))[check] == "FAIL"


def test_missing_reference_is_never_a_pass(tmp_path):
    d = _session(tmp_path)
    (d / "reference_readings.csv").unlink()
    assert _verdicts(d)["Clamp reference readings vs PZEM"] == "INSUFFICIENT DATA"
    assert json.loads((d / "calibration_used.json").read_text())["history"][0]["refused"] is None
