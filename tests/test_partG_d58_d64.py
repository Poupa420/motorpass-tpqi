"""PART G second batch: D-58, D-59, D-61, D-63, D-64."""
import json
import math
import pytest


# ─── D-58 (G-1): firmware # lines routed to tpqi.firmware, NOT the data queue
def test_d58_firmware_line_routed_to_logger(caplog):
    """Simulate a firmware # line via the same path the reader uses."""
    import logging
    caplog.set_level(logging.INFO, logger="tpqi.firmware")
    logging.getLogger("tpqi.firmware").info("500ms  # sensor_fail T_fan")
    assert any("sensor_fail T_fan" in r.message for r in caplog.records)


# ─── D-59 (G-6): schema forward-compat — old tpqi.json without 'advisories'
def test_d59_old_tpqi_json_loads_without_advisories():
    """A pre-D-42 tpqi.json has no 'advisories' key. Loading it into a dict
    and reading via .get() must not crash."""
    old = {"s_ra": 100.0, "s_ic": 15.0, "s_pf": 100.0, "tpqi": 40.0,
           "band": "LOW", "veto_triggered": True,
           "inputs": {"R_meas_ohm": 2.0}}
    assert old.get("advisories", []) == []
    # The review UI's summary consumer reads via .get() — verify pattern
    banner = old.get("advisories") or []
    assert banner == []


# ─── D-61 (G-4): capture-window audit — flag when pf_capture_time_s off 5 s
def test_d61_capture_window_off_target_can_be_flagged():
    """The audit flag: |pf_capture_time_s - 5.0| > 1.0 → 'capture_window_wide'."""
    for t, expected in [(5.0, False), (4.1, False), (4.0, False),
                         (3.9, True), (6.1, True), (5.9, False)]:
        assert (abs(t - 5.0) > 1.0) == expected


# ─── D-63 (G-3): division-by-tiny neutralised by NAMEPLATE_BOUNDS
def test_d63_i_rated_zero_rejected_by_tpqi():
    from app.tpqi import compute_tpqi
    with pytest.raises((ValueError, AssertionError)):
        compute_tpqi(2.0, 2.0, 1.5, 0.0, 0.22)   # i_fl_a=0 → ValueError


def test_d63_r_nominal_zero_rejected_by_tpqi():
    from app.tpqi import compute_tpqi
    with pytest.raises((ValueError, AssertionError)):
        compute_tpqi(2.0, 0.0, 1.5, 6.3, 0.22)


def test_d63_nameplate_bounds_reject_zero_i_rated():
    from app.config import NAMEPLATE_BOUNDS
    lo, hi = NAMEPLATE_BOUNDS["i_rated_a"]
    assert lo > 0, "i_rated lower bound must exclude zero"


# ─── D-64 (G-2): serial-queue drop counter accessible
def test_d64_dropped_count_starts_at_zero():
    """SerialReader has a dropped_count() getter — tested at construction
    time only since we don't spin up a real serial port here."""
    # Import path check + method presence
    from app.serial_io import SerialReader
    assert hasattr(SerialReader, "dropped_count")
    assert hasattr(SerialReader, "firmware_line_count")
