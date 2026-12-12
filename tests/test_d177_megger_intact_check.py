"""D-177 (user decision 2026-10-24): the megger step only answers "is the
winding intact?" from readings at 1 min and 3 min. The Meco-G shows "1"
(or OL) when over range — that is ≥ meter max, never 1 MΩ. No PI ratio."""
import json

from app.config import IR_MIN_MOHM, PI_METER_MAX_MOHM
from app.pi_test import PiResult, compute_ir_check, parse_megger_entry


def test_over_range_one_is_never_one_megohm():
    v, over = parse_megger_entry("over_range", None)
    assert over and v == PI_METER_MAX_MOHM and v != 1.0
    r = compute_ir_check(v, v, r1_over=over, r3_over=over)
    assert r.r_1min_mohm == PI_METER_MAX_MOHM and r.r_1min_over_range
    assert r.r_3min_mohm == PI_METER_MAX_MOHM and r.r_3min_over_range


def test_number_at_meter_max_counts_as_over_range():
    assert parse_megger_entry("number", PI_METER_MAX_MOHM) == (PI_METER_MAX_MOHM, True)
    assert parse_megger_entry("number", 350.0) == (350.0, False)
    assert parse_megger_entry("short", None) == (0.0, False)


def test_both_over_range_is_intact_and_no_pi():
    r = compute_ir_check(PI_METER_MAX_MOHM, PI_METER_MAX_MOHM, r1_over=True, r3_over=True,
                         p_rated_kw=1.5)
    assert r.band == "INTACT" and r.pi is None and r.r_10min_mohm is None
    assert "INTACT" in r.verdict and f"≥ {PI_METER_MAX_MOHM:g} MΩ" in r.verdict


def test_one_minute_below_minimum_is_fault():
    r = compute_ir_check(IR_MIN_MOHM - 0.5, 800.0)
    assert r.band == "FAULT" and "1 min" in r.verdict
    r0 = compute_ir_check(0.0, 0.0)                      # dead short to frame
    assert r0.band == "FAULT" and "short" in r0.verdict.lower()


def test_three_minute_reading_stored_and_drop_reported():
    r = compute_ir_check(900.0, 400.0)
    d = r.as_dict()
    assert d["r_3min_mohm"] == 400.0 and d["r_1min_mohm"] == 900.0
    assert r.band == "INTACT" and "fell" in r.verdict
    up = compute_ir_check(400.0, 900.0)
    assert "fell" not in up.verdict


def test_old_ten_minute_file_still_loads():
    old = {"r_1min_mohm": 2000.0, "r_10min_mohm": 2000.0, "pi": None, "band": "OVER_RANGE",
           "test_voltage_v": 1000, "verdict": "x", "dated": "2026-10-24T15:25:24+03:00",
           "ieee43_in_scope": True, "scope_note": "", "interpretability_note": ""}
    r = PiResult(**json.loads(json.dumps(old)))
    assert r.r_10min_mohm == 2000.0 and r.r_3min_mohm is None and r.band == "OVER_RANGE"
