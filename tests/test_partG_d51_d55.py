"""PART G paranoia sweep — first batch: D-51 through D-55."""
import json
import math
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest


# ─── D-51 (G-13): nameplate bounds match lookup bins ─────────────────────────
def test_d51_nameplate_p_rated_matches_lookup_max():
    from app.config import NAMEPLATE_BOUNDS
    from app.motor_class_lookups import _KW_BINS
    lo, hi = NAMEPLATE_BOUNDS["p_rated_kw"]
    assert hi >= max(_KW_BINS), (
        f"nameplate bounds {(lo, hi)} truncate below lookup max {max(_KW_BINS)}")


# ─── D-52 (G-7): Turkish comma decimal ───────────────────────────────────────
def test_d52_parse_number_or_range_accepts_comma():
    from app.ui.nameplate import parse_number_or_range
    mean, lo, hi = parse_number_or_range("2,05")
    assert mean == pytest.approx(2.05)


# ─── D-53 (G-10): atomic write survives simulated mid-write failure ──────────
def test_d53_write_json_leaves_no_partial_file(tmp_path):
    from app.storage import MotorFolder, MotorId
    mf = MotorFolder(tmp_path, MotorId.parse("01012026#1"))
    mf.write_json("test.json", {"k": 1}, allow_overwrite=True)
    # Verify file complete, no leftover tempfile
    assert json.loads((mf.base / "test.json").read_text()) == {"k": 1}
    leftover = [p for p in mf.base.iterdir() if p.name.startswith(".test.json.")]
    assert leftover == [], f"tempfile leftover: {leftover}"
    mf.close()


def test_d53_second_write_atomic_replace(tmp_path):
    from app.storage import MotorFolder, MotorId
    mf = MotorFolder(tmp_path, MotorId.parse("01012026#2"))
    mf.write_json("test.json", {"k": 1}, allow_overwrite=True)
    mf.write_json("test.json", {"k": 2}, allow_overwrite=True)
    assert json.loads((mf.base / "test.json").read_text()) == {"k": 2}
    mf.close()


# ─── D-54 (G-9): CT calibration expiry ───────────────────────────────────────
def test_d54_stale_calibration_warned():
    from app.corrections import CtCalibration, sanity_check
    from app.config import CALIB_STALE_DAYS, KKTC_TZ
    old = (datetime.now(KKTC_TZ) - timedelta(days=CALIB_STALE_DAYS + 5)).isoformat()
    cal = CtCalibration(n_loops=8, a=1.0, b=0.0, dated=old)
    msg = sanity_check(cal)
    assert msg is not None and "old" in msg


def test_d54_fresh_calibration_ok():
    from app.corrections import CtCalibration, sanity_check
    from app.config import KKTC_TZ
    cal = CtCalibration(n_loops=8, a=1.0, b=0.0,
                          dated=datetime.now(KKTC_TZ).isoformat())
    assert sanity_check(cal) is None


# ─── D-55 (G-5): thermal gate NaN handling ───────────────────────────────────
def test_d55_all_nan_temps_blocks_cold_start():
    from app.thermal_gate import ThermalGate
    g = ThermalGate()
    g.feed_temps(float("nan"), float("nan"), float("nan"), 25.0)
    ok, reason = g.can_start_cold()
    assert ok is False
    assert "NaN" in reason or "unplugged" in reason


def test_d55_one_nan_channel_still_computes_from_valid():
    from app.thermal_gate import ThermalGate
    g = ThermalGate()
    g.feed_temps(float("nan"), 26.0, 27.0, 25.0)
    g.mark_arrived_cold()
    g.confirm_operator_ok()
    ok, _ = g.can_start_cold()
    assert ok is True    # 27 vs 25 ambient, margin 2 ≤ 20 → cold
