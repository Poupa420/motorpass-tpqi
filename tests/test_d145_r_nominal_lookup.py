"""D-145: R_nominal lookup returns a table entry's own value / uncertainty /
source on an exact rating; caliper formula pinned numerically.

A motor rated exactly at the first or last table rating (0.37 kW — a common
small-pump rating — or 3.0 kW) was labelled "below smallest / above largest
entry" and got its uncertainty widened by 10 points.
"""
import math

import pytest

from app.tpqi import SP_R_NOMINAL_LOOKUP, _interpolate_lookup, r_nominal_from_caliper


@pytest.mark.parametrize("row", SP_R_NOMINAL_LOOKUP)
def test_exact_rating_returns_the_table_row(row):
    p, r, u, src = row
    assert _interpolate_lookup(p) == (r, u, src)


def test_true_extrapolation_still_widens():
    p0, r0, u0, _ = SP_R_NOMINAL_LOOKUP[0]
    r, u, src = _interpolate_lookup(p0 / 2)
    assert (r, u) == (r0, u0 + 10.0) and "below smallest" in src


def test_caliper_formula_value():                 # R = 4ρL / (πd²)   (kills the 4 → 5 mutant)
    rho, d_mm, l_turn, n = 1.724e-8, 0.80, 0.15, 400
    expected = 4 * rho * (l_turn * n) / (math.pi * (d_mm * 1e-3) ** 2)
    assert r_nominal_from_caliper(d_mm, l_turn, n, rho_ohm_m=rho) == pytest.approx(expected, rel=1e-12)


@pytest.mark.parametrize("args", [(0.0, 0.15, 400), (0.8, 0.0, 400), (0.8, 0.15, 0), (-1, 0.15, 400)])
def test_caliper_rejects_non_positive_inputs(args):
    with pytest.raises(ValueError, match=r"^wire_diameter, mean_turn_length, n_turns must all be > 0$"):
        r_nominal_from_caliper(*args)
