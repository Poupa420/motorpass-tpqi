"""D-47: housing→winding thermal correction."""
import pytest
from app.thermal_correction import (
    estimate_winding_temp_c, thermal_resistance_h2w,
    R_TH_HOUSING_TO_WINDING_REF_K_PER_W, R_TH_REF_KW,
)


def test_reference_frame_returns_ref_rth():
    assert thermal_resistance_h2w(R_TH_REF_KW) == pytest.approx(
        R_TH_HOUSING_TO_WINDING_REF_K_PER_W, rel=1e-6)


def test_small_motor_higher_thermal_resistance():
    # Smaller motor → less surface area → higher R_th → hotter winding for
    # same P_loss.
    assert thermal_resistance_h2w(0.37) > thermal_resistance_h2w(1.5)


def test_motor_1_canonical_delta():
    # Motor 24072026#1 at rated: 80 °C housing + ~6 K winding rise (D-47)
    t_w = estimate_winding_temp_c(80.0, 6.3, 2.4, 1.5)
    assert 84 < t_w < 88


def test_zero_current_no_rise():
    assert estimate_winding_temp_c(70.0, 0.0, 2.4, 1.5) == 70.0
