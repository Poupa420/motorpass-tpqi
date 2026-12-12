"""D-129: tests that kill mutants which survived the overnight mutmut run in
the critical data-in / calibration / scoring modules. Each block names the
surviving mutation it pins."""
import math

import pytest

from app.corrections import (
    CtCalibration,
    correct_current,
    correct_power,
    fit_clamp_poly,
    sanity_check,
)
from app.tpqi import _triangular_score, score_pf
from app.validator import AgeSample, BurstSample, SlowSample, parse_line

S15 = "S,{V},1.234,250.50,{PF},50.00,0.0,{T},26.00,27.00,24.00,512,0.00,0,0.0000,0.0000"


# ── validator ────────────────────────────────────────────────────────────────
def test_burst_fields_land_in_their_own_slots():          # mutants 184, 196–199, 204
    b = parse_line("B,1500,0.0100,-0.0200,0.9900")
    assert isinstance(b, BurstSample)
    assert (b.t_ms, b.ax, b.ay, b.az) == (1500, 0.0100, -0.0200, 0.9900)
    assert b.raw_line == "B,1500,0.0100,-0.0200,0.9900"


def test_raw_line_is_kept_on_every_sample():               # mutants 94, 104, 159, 165
    line = S15.format(V="230.10", PF="0.880", T="25.00")
    s = parse_line(line)
    assert isinstance(s, SlowSample) and s.raw_line == line
    a = parse_line("A,300,400,500,600,700")
    assert isinstance(a, AgeSample) and a.raw_line == "A,300,400,500,600,700"


@pytest.mark.parametrize("V,PF,T", [("300.00", "0.880", "25.00"),       # V upper bound
                                    ("230.00", "1.050", "25.00"),       # PF upper bound
                                    ("230.00", "0.880", "1400.00"),     # T upper bound
                                    ("230.00", "0.880", "-50.00")])     # T lower bound
def test_range_bounds_are_inclusive(V, PF, T):              # _in / _in_or_nan boundary mutants
    assert isinstance(parse_line(S15.format(V=V, PF=PF, T=T)), SlowSample)


def test_discarded_columns_are_not_parsed():                # mutant 20 (parts[:13])
    f = S15.format(V="230.10", PF="0.880", T="25.00").split(",")
    f[13] = "garbage"                                       # FLOWPULSES slot — dropped field
    assert isinstance(parse_line(",".join(f)), SlowSample)


# ── corrections ──────────────────────────────────────────────────────────────
def test_n_loops_error_message():                           # message mutants
    for fn in (correct_current, correct_power):
        with pytest.raises(ValueError, match=r"^n_loops must be >= 1$"):
            fn(1.0, CtCalibration(n_loops=0))


@pytest.mark.parametrize("kw,warns", [
    (dict(n_loops=1), False), (dict(n_loops=15), False), (dict(n_loops=16), True),
    (dict(a=0.5), False), (dict(a=2.0), False), (dict(a=2.01), True), (dict(a=0.49), True),
    (dict(b=0.5), False), (dict(b=0.51), True), (dict(b=2.0), True)])
def test_sanity_check_boundaries(kw, warns):                # sanity_check boundary mutants
    assert (sanity_check(CtCalibration(**kw)) is not None) is warns


@pytest.mark.parametrize("b,text", [(0.7, "~137 W"),        # 0.7 A × 230 V × 0.85
                                    (1.5, "~293 W"),        # distinguishes 230 V from 231 V
                                    (2.0, "~391 W"),        # 2.0 is still the divergence branch
                                    (2.5, "looks abnormal")])
def test_sanity_check_offset_messages(b, text):             # mutants 12, 13, 17, 18, 20, 21
    msg = sanity_check(CtCalibration(b=b))
    assert msg is not None and text in msg


def test_fit_clamp_poly_two_points_and_missing_loops():     # mutants 7, 15, 16
    r = [{"pzem_a": 8.0, "clamp_a": 2.5, "n_loops": 8},     # x = 1 → 2·1 + 0.5
         {"pzem_a": 9.0, "clamp_a": 99.0},                  # no n_loops: skipped, not a stop
         {"pzem_a": 16.0, "clamp_a": 4.5, "n_loops": 8}]    # x = 2 → 2·2 + 0.5
    assert fit_clamp_poly(r) == pytest.approx([0.5, 2.0])   # not the identity fallback [0, 1]


# ── tpqi scoring ─────────────────────────────────────────────────────────────
def test_triangular_rejects_zero_tolerance():               # mutant tol < 0
    with pytest.raises(ValueError, match=r"^tol must be positive$"):
        _triangular_score(1.0, 1.0, 0.0)


def test_triangular_near_the_zero_edge():                   # mutant max(1.0, …)
    assert _triangular_score(2.99, 0.0, 1.0) == pytest.approx(0.5)


def test_score_pf_nan_propagates_and_range_is_enforced():   # score_pf mutants 2–12
    assert math.isnan(score_pf(float("nan")))
    assert score_pf(1.05) == 0.0                            # inclusive upper bound, far from 0.22
    for bad in (1.06, 1.5, -0.01, float("inf")):
        with pytest.raises(ValueError, match=r"PF must be finite in \[0, 1\.05\]"):
            score_pf(bad)


def test_calibration_staleness_boundary():                  # mutant 26 (age >= stale)
    from datetime import datetime, timedelta

    from app.config import CALIB_STALE_DAYS, KKTC_TZ
    at = lambda d: CtCalibration(dated=(datetime.now(KKTC_TZ) - timedelta(days=d, hours=1)).isoformat())  # noqa: E731
    assert sanity_check(at(CALIB_STALE_DAYS)) is None       # exactly the limit: still fresh
    assert "days old" in (sanity_check(at(CALIB_STALE_DAYS + 1)) or "")
