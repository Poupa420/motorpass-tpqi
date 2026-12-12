"""PART H — no-load V² regression tests."""
from __future__ import annotations

import numpy as np
import pytest

from app.noload_sweep import (
    MIN_POINTS_FOR_FIT,
    MIN_V_SPAN_FRACTION,
    fit_sweep,
)


def test_recovers_known_intercept_and_slope():
    rng = np.random.default_rng(0)
    Vs = np.array([260.0, 240.0, 220.0, 200.0, 180.0, 160.0, 140.0, 120.0])
    Is = np.full_like(Vs, 3.0)
    R_hot = 2.0
    P_fw_true = 25.0
    slope_true = 0.003
    P_meas = (P_fw_true + slope_true * Vs ** 2 + (Is ** 2) * R_hot
              + rng.normal(0, 1.0, size=Vs.size))
    r = fit_sweep(Vs, Is, P_meas, R_hot)
    assert not r.refused
    assert r.intercept_w is not None and r.slope_w_per_v2 is not None
    # Intercept within the 95 % CI of the true value
    lo, hi = r.intercept_ci95
    assert lo < P_fw_true < hi, r
    # Slope within its CI
    slo, shi = r.slope_ci95
    assert slo < slope_true < shi, r
    assert r.r_squared > 0.99


def test_refuses_short_sweep():
    r = fit_sweep(v_rms=[230.0, 220.0, 210.0],
                    i_rms=[3.0, 3.0, 3.0],
                    p_in_w=[45.0, 42.0, 40.0], r_hot_ohm=2.0)
    assert r.refused is True
    assert str(MIN_POINTS_FOR_FIT) in r.refused_reason
    assert r.slope_w_per_v2 is None
    assert r.intercept_w is None


def test_refuses_flat_voltage_range():
    Vs = [230.0, 232.0, 234.0, 236.0, 238.0, 240.0]
    Is = [3.0] * 6
    Ps = [45.0, 46.0, 47.0, 48.0, 49.0, 50.0]
    r = fit_sweep(Vs, Is, Ps, r_hot_ohm=2.0)
    assert r.refused is True
    assert "flat" in r.refused_reason
    assert f"{MIN_V_SPAN_FRACTION*100:.0f}" in r.refused_reason


def test_length_mismatch_raises():
    with pytest.raises((ValueError, AssertionError)):
        fit_sweep([230.0, 220.0], [3.0], [45.0, 42.0], r_hot_ohm=2.0)
