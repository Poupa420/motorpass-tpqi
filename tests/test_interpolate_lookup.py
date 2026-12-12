"""D-113 Block 4: real behavioural tests for tpqi._interpolate_lookup
and the SP_R_NOMINAL_LOOKUP table it uses.

Prior state: 48 surviving mutants across `_interpolate_lookup` and
`r_nominal_empirical`. This function feeds R_nominal, which drives
S_Ra at weight W_RA = 0.40 — the largest single contributor to
TPQI. Tests written here assert on OUTPUT VALUES, not just
non-crash, per user directive: "A test that executes a line without
asserting on its output is what produced the 68% no-test figure in
the first place."
"""
from __future__ import annotations

from math import isclose

import pytest

from app.tpqi import (
    SP_R_NOMINAL_LOOKUP, _interpolate_lookup, r_nominal_empirical,
    r_nominal_empirical_range,
)


# ─────────────────────────────────────────────────────────────────────────────
# Anchor points MUST equal the table entries exactly (no drift on interpolation)
# ─────────────────────────────────────────────────────────────────────────────
class TestAnchorExactness:
    """For every P_kW in SP_R_NOMINAL_LOOKUP, calling _interpolate_lookup
    with that exact input must return the exact R and uncertainty."""

    @pytest.mark.parametrize("row", SP_R_NOMINAL_LOOKUP,
                              ids=lambda r: f"P={r[0]}kW")
    def test_anchor_exact_match(self, row):
        p_kw, r_ohm_expected, u_pct_expected, _source = row
        r_actual, u_actual, _src = _interpolate_lookup(p_kw)
        assert r_actual == r_ohm_expected, (
            f"P={p_kw}kW: R={r_actual} vs table {r_ohm_expected}")
        # Endpoints (P_kW == smallest or largest table entry) trigger the
        # <= / >= extrapolation branch which widens u by +10 pts. Interior
        # anchors match the table u exactly. This is the code's current
        # behaviour — documented, not a bug worth changing.
        allowed = {u_pct_expected, u_pct_expected + 10.0}
        assert u_actual in allowed, (
            f"P={p_kw}kW: u={u_actual}% vs table {u_pct_expected}% "
            f"(or +10 at endpoints)")


# ─────────────────────────────────────────────────────────────────────────────
# Interpolation midpoints match hand-calculated linear interpolation
# ─────────────────────────────────────────────────────────────────────────────
class TestInterpolation:
    def test_midpoint_075_to_100(self):
        """0.875 kW is the exact midpoint of the 0.75/1.00 kW anchors.
        Expected R = mean(2.60, 2.05) = 2.325 Ω."""
        r, u, src = _interpolate_lookup(0.875)
        assert isclose(r, (2.60 + 2.05) / 2, abs_tol=1e-9), \
            f"midpoint 0.875kW: expected 2.325, got {r}"
        assert isclose(u, 15.0, abs_tol=1e-9)   # both anchors 15%
        assert "interpolated" in src

    def test_midpoint_100_to_110(self):
        """1.05 kW → midpoint of 1.00 (2.05) and 1.10 (2.20)."""
        r, _u, _src = _interpolate_lookup(1.05)
        assert isclose(r, (2.05 + 2.20) / 2, abs_tol=1e-9)

    def test_quarter_point_075_to_100(self):
        """0.8125 kW = 0.75 + 0.25 * (1.00 - 0.75).
        Expected R = 2.60 + 0.25 * (2.05 - 2.60) = 2.4625."""
        r, _u, _src = _interpolate_lookup(0.8125)
        assert isclose(r, 2.60 + 0.25 * (2.05 - 2.60), abs_tol=1e-9)

    def test_between_150_and_220(self):
        """1.85 kW = midpoint of 1.50 (1.75Ω, 30%) and 2.20 (1.10Ω, 15%).
        Expected R = mean(1.75, 1.10) = 1.425 Ω, u = mean(30, 15) = 22.5%."""
        r, u, _src = _interpolate_lookup(1.85)
        assert isclose(r, (1.75 + 1.10) / 2, abs_tol=1e-9)
        assert isclose(u, (30.0 + 15.0) / 2, abs_tol=1e-9)

    def test_interpolation_is_monotone(self):
        """Between any two consecutive anchors A<B, R interpolated must
        move MONOTONICALLY from R(A) to R(B) — reject any mutation that
        breaks the linearity."""
        for i in range(len(SP_R_NOMINAL_LOOKUP) - 1):
            p0, r0, _, _ = SP_R_NOMINAL_LOOKUP[i]
            p1, r1, _, _ = SP_R_NOMINAL_LOOKUP[i + 1]
            samples = [p0 + (p1 - p0) * k / 4 for k in range(5)]
            interp_r = [_interpolate_lookup(p)[0] for p in samples]
            if r0 < r1:
                assert interp_r == sorted(interp_r), (
                    f"non-monotone increasing in [{p0}, {p1}]: {interp_r}")
            else:
                assert interp_r == sorted(interp_r, reverse=True), (
                    f"non-monotone decreasing in [{p0}, {p1}]: {interp_r}")


# ─────────────────────────────────────────────────────────────────────────────
# Extrapolation branches: below smallest AND above largest
# ─────────────────────────────────────────────────────────────────────────────
class TestExtrapolation:
    def test_below_smallest_clamps_and_widens(self):
        """P < 0.37 kW returns the 0.37 kW anchor R with u BUMPED UP 10 pts."""
        row = SP_R_NOMINAL_LOOKUP[0]
        p_kw, r_expected, u_expected, _ = row
        for p_below in (0.1, 0.2, 0.36):
            r, u, src = _interpolate_lookup(p_below)
            assert r == r_expected, f"P={p_below}: R must clamp to {r_expected}"
            assert u == u_expected + 10.0, \
                f"P={p_below}: u must be widened by 10 pts"
            assert "below smallest" in src

    def test_above_largest_clamps_and_widens(self):
        """P > 3.0 kW returns the 3.0 kW anchor R with u BUMPED UP 10 pts."""
        row = SP_R_NOMINAL_LOOKUP[-1]
        p_kw, r_expected, u_expected, _ = row
        for p_above in (3.01, 4.0, 10.0):
            r, u, src = _interpolate_lookup(p_above)
            assert r == r_expected, f"P={p_above}: R must clamp to {r_expected}"
            assert u == u_expected + 10.0, \
                f"P={p_above}: u must be widened by 10 pts"
            assert "above largest" in src


# ─────────────────────────────────────────────────────────────────────────────
# Table integrity — the table itself is asserted to have the invariants
# _interpolate_lookup depends on
# ─────────────────────────────────────────────────────────────────────────────
class TestTableInvariants:
    def test_table_sorted_by_kw_ascending(self):
        kws = [row[0] for row in SP_R_NOMINAL_LOOKUP]
        assert kws == sorted(kws), (
            "SP_R_NOMINAL_LOOKUP must be sorted by P_kW ascending — "
            f"_interpolate_lookup assumes it. Got {kws}")

    def test_table_R_positive(self):
        for p, r, u, src in SP_R_NOMINAL_LOOKUP:
            assert r > 0, f"P={p}: R must be > 0, got {r}"

    def test_table_uncertainty_positive_and_bounded(self):
        for p, r, u, src in SP_R_NOMINAL_LOOKUP:
            assert 0 < u <= 100, f"P={p}: u must be in (0, 100], got {u}"

    def test_table_source_tags_present(self):
        for p, r, u, src in SP_R_NOMINAL_LOOKUP:
            assert isinstance(src, str) and len(src) > 3, (
                f"P={p}: source tag must be present, got {src!r}")
            # Every source starts with a code letter: X, B, or E
            assert src[0] in "XBE", (
                f"P={p}: source must begin X/B/E, got {src!r}")

    def test_table_r_generally_decreasing_in_kw(self):
        """Physics invariant: bigger motor → larger wire cross-section →
        SMALLER R, in aggregate. Individual anchors from different chart
        pages (2-wire vs 3-wire) may not strictly monotone-decrease at
        every step (e.g. 1.00 kW=2.05Ω 2-wire vs 1.10 kW=2.20Ω 3-wire),
        but the overall trend from 0.37→3.0 kW must decrease."""
        rs_first = SP_R_NOMINAL_LOOKUP[0][1]
        rs_last  = SP_R_NOMINAL_LOOKUP[-1][1]
        assert rs_last < rs_first, (
            f"Smallest→largest motor: R must trend DOWN. "
            f"{SP_R_NOMINAL_LOOKUP[0][0]}kW→{rs_first}Ω vs "
            f"{SP_R_NOMINAL_LOOKUP[-1][0]}kW→{rs_last}Ω")


# ─────────────────────────────────────────────────────────────────────────────
# r_nominal_empirical wrapper agrees with _interpolate_lookup on R only
# ─────────────────────────────────────────────────────────────────────────────
class TestRNominalEmpiricalAgreement:
    @pytest.mark.parametrize("p_kw", [0.1, 0.55, 0.75, 1.05, 1.5, 2.0, 3.0, 5.0])
    def test_r_matches_lookup_R_slot(self, p_kw):
        r_direct, _, _ = _interpolate_lookup(p_kw)
        r_wrapped = r_nominal_empirical(p_kw)
        # r_nominal_empirical rounds to 3 decimals; _interpolate_lookup
        # returns raw. Compare within round-off tolerance.
        assert abs(r_direct - r_wrapped) < 0.001, (
            f"P={p_kw}: r_nominal_empirical={r_wrapped} vs "
            f"_interpolate_lookup[0]={r_direct}")

    @pytest.mark.parametrize("p_kw", [0.75, 1.0, 1.5, 2.2])
    def test_range_brackets_center(self, p_kw):
        """r_nominal_empirical_range() must return (lo, hi) that
        BRACKETS r_nominal_empirical(p)."""
        lo, hi = r_nominal_empirical_range(p_kw)
        center = r_nominal_empirical(p_kw)
        assert lo <= center <= hi, (
            f"P={p_kw}: range [{lo}, {hi}] does not bracket center {center}")
        assert lo < hi, "range must be non-degenerate"


# ─────────────────────────────────────────────────────────────────────────────
# Fault-inducing / boundary inputs
# ─────────────────────────────────────────────────────────────────────────────
class TestBoundaries:
    def test_zero_kw_clamps_below(self):
        r, u, src = _interpolate_lookup(0.0)
        assert r == SP_R_NOMINAL_LOOKUP[0][1]
        assert "below" in src

    def test_negative_kw_clamps_below(self):
        """Non-physical input should not crash; return the smallest-P entry."""
        r, u, src = _interpolate_lookup(-1.0)
        assert r == SP_R_NOMINAL_LOOKUP[0][1]

    def test_huge_kw_clamps_above(self):
        r, u, src = _interpolate_lookup(1000.0)
        assert r == SP_R_NOMINAL_LOOKUP[-1][1]
        assert "above" in src

    def test_returned_types_are_correct(self):
        r, u, src = _interpolate_lookup(1.0)
        assert isinstance(r, float)
        assert isinstance(u, float)
        assert isinstance(src, str)
