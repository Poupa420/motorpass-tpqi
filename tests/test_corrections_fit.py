"""D-113 Block 4: behavioural tests for corrections.fit_clamp_linear
+ correct_current/power boundary handling. Prior state: 7 surviving mutants.
"""
from __future__ import annotations

import math

import pytest

from app.corrections import (
    CtCalibration,
    correct_current,
    correct_power,
    fit_clamp_linear,
)


class TestCorrectCurrent:
    def test_identity_calibration(self):
        cal = CtCalibration(n_loops=1, a=1.0, b=0.0)
        assert correct_current(10.0, cal) == 10.0

    def test_scaled_by_n_loops(self):
        """8 turns: per-turn = I_pzem / 8; identity slope → i_true = 10/8 = 1.25."""
        cal = CtCalibration(n_loops=8, a=1.0, b=0.0)
        assert correct_current(10.0, cal) == 1.25

    def test_slope_applied(self):
        cal = CtCalibration(n_loops=8, a=0.9, b=0.0)
        assert correct_current(10.0, cal) == pytest.approx(0.9 * 10.0 / 8)

    def test_offset_applied(self):
        cal = CtCalibration(n_loops=8, a=1.0, b=0.5)
        assert correct_current(0.0, cal) == 0.5

    def test_zero_n_loops_raises(self):
        cal = CtCalibration(n_loops=0, a=1.0, b=0.0)
        with pytest.raises(ValueError, match="n_loops"):
            correct_current(1.0, cal)

    def test_negative_n_loops_raises(self):
        cal = CtCalibration(n_loops=-5, a=1.0, b=0.0)
        with pytest.raises(ValueError, match="n_loops"):
            correct_current(1.0, cal)

    def test_negative_pzem_i_is_visible(self):
        """A bogus negative from PZEM must survive as visibly-negative, not
        get silently zero-floored. D-113: negative I is a sensor-error
        signature; the caller decides how to handle."""
        cal = CtCalibration(n_loops=8, a=1.0, b=0.0)
        assert correct_current(-2.0, cal) < 0


class TestCorrectPower:
    def test_scaled_by_n_loops(self):
        cal = CtCalibration(n_loops=8, a=1.0, b=999.0)   # b is ignored
        assert correct_power(80.0, cal) == 10.0

    def test_slope_applied(self):
        cal = CtCalibration(n_loops=8, a=0.9, b=0.0)
        assert correct_power(80.0, cal) == pytest.approx(0.9 * 80.0 / 8)

    def test_zero_n_loops_raises(self):
        cal = CtCalibration(n_loops=0, a=1.0, b=0.0)
        with pytest.raises(ValueError):
            correct_power(1.0, cal)


class TestFitClampLinear:
    def test_empty_returns_identity(self):
        assert fit_clamp_linear([]) == (1.0, 0.0)

    def test_single_point_returns_identity(self):
        assert fit_clamp_linear([{"pzem_a": 10, "clamp_a": 8, "n_loops": 8}]) \
            == (1.0, 0.0)

    def test_two_points_recovers_slope(self):
        """Points (1, 2), (2, 4) → y = 2x → a=2, b=0."""
        r = [{"pzem_a": 8, "clamp_a": 2, "n_loops": 8},    # x=1, y=2
             {"pzem_a": 16, "clamp_a": 4, "n_loops": 8}]   # x=2, y=4
        a, b = fit_clamp_linear(r)
        assert math.isclose(a, 2.0, abs_tol=1e-9)
        assert math.isclose(b, 0.0, abs_tol=1e-9)

    def test_three_points_fit_through_origin(self):
        """D-175 (user decision: no offset). Points (1, 3), (2, 5), (3, 7):
        least squares through 0 → a = Σxy/Σx² = 34/14, b = 0."""
        r = [{"pzem_a": 8, "clamp_a": 3, "n_loops": 8},
             {"pzem_a": 16, "clamp_a": 5, "n_loops": 8},
             {"pzem_a": 24, "clamp_a": 7, "n_loops": 8}]
        a, b = fit_clamp_linear(r)
        assert math.isclose(a, 34 / 14, abs_tol=1e-9)
        assert b == 0.0

    def test_missing_n_loops_skipped(self):
        r = [{"pzem_a": 10, "clamp_a": 8},   # missing n_loops → skipped
             {"pzem_a": 8, "clamp_a": 2, "n_loops": 8},
             {"pzem_a": 16, "clamp_a": 4, "n_loops": 8}]
        a, b = fit_clamp_linear(r)
        assert math.isclose(a, 2.0, abs_tol=1e-9)

    def test_zero_n_loops_treated_as_missing(self):
        r = [{"pzem_a": 10, "clamp_a": 8, "n_loops": 0},   # skipped
             {"pzem_a": 8, "clamp_a": 2, "n_loops": 8}]
        # Only 1 valid → identity
        assert fit_clamp_linear(r) == (1.0, 0.0)

    def test_degenerate_xs_returns_identity(self):
        """All x zero → Σx² = 0 → identity fallback (no divide by 0)."""
        r = [{"pzem_a": 0, "clamp_a": 2, "n_loops": 8},
             {"pzem_a": 0, "clamp_a": 3, "n_loops": 8}]
        assert fit_clamp_linear(r) == (1.0, 0.0)

    def test_noisy_data_regression_slope_close_to_true(self):
        """5 points with noise around y = 0.9x. Regression a should be
        within ±5% of 0.9."""
        true_a = 0.9
        r = []
        # Use deterministic small perturbations
        for x, dy in ((1.0, +0.02), (2.0, -0.01), (3.0, +0.03), (4.0, -0.02), (5.0, +0.01)):
            r.append({"pzem_a": 8 * x, "clamp_a": true_a * x + dy, "n_loops": 8})
        a, b = fit_clamp_linear(r)
        assert abs(a - true_a) / true_a < 0.05

    def test_variable_n_loops_across_readings(self):
        """Different N per reading — regression should still recover slope."""
        # y = 0.5 x; N varies but pzem_a / N produces (1, 2, 3)
        r = [{"pzem_a": 8, "clamp_a": 0.5, "n_loops": 8},   # x=1
             {"pzem_a": 20, "clamp_a": 1.0, "n_loops": 10}, # x=2
             {"pzem_a": 24, "clamp_a": 1.5, "n_loops": 8}]  # x=3
        a, b = fit_clamp_linear(r)
        assert math.isclose(a, 0.5, abs_tol=1e-9)
