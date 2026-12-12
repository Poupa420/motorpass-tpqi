"""D-198: when R_nominal IS the R_meas reading (D-190), the Monte Carlo must
draw ONE resistance sample for both — R_meas/R_nominal ≡ 1, S_Ra ≡ 100. Drawing
them independently (multimeter u on one, ±40 % lookup-band u on the other)
invented S_Ra spread and inflated #1/#2's intervals."""
from app.uncertainty import propagate_tpqi_uncertainty_dual, uncertainty_block


def test_same_reading_has_no_resistance_spread():
    # I ratio 0.9 (S_Ic pinned 0), PF 0.6 (S_PF pinned 0) → only S_Ra could move.
    u = propagate_tpqi_uncertainty_dual(2.2, 2.2, 9.0, 10.0, 0.6, n_samples=2000)
    assert (u.mc.tpqi_ci95_low, u.mc.tpqi_ci95_high) == (40.0, 40.0)
    assert u.gum.u_tpqi == 0.0


def test_independent_reference_still_propagates_its_uncertainty():
    u = propagate_tpqi_uncertainty_dual(2.2, 2.25, 9.0, 10.0, 0.6, n_samples=2000)
    assert u.mc.tpqi_ci95_high - u.mc.tpqi_ci95_low > 0


def test_block_records_the_correlation():
    b = uncertainty_block(2.2, 2.2, 9.0, 10.0, 0.6, "usb")
    assert b["r_correlation"] == "same_reading"
    assert uncertainty_block(2.2, 2.25, 9.0, 10.0, 0.6, "usb")["r_correlation"] == "independent"
