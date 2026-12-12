"""D-182: uncoupled is the default. An uncoupled run never gets an efficiency
or an annual waste; its loss is split per IEEE 114 §7.4 without double-
counting I²R (motor #1 operational: 191 + 411 W > 423 W 'INCONSISTENT')."""
from app.equation_register import verify_EQ35
from app.power_analysis import analyse_uncoupled


def test_motor1_operational_point_is_consistent():
    r = analyse_uncoupled(229.3, 8.883, 0.21, p_in_w=423.2, r_cold_ohm=2.2,
                          winding_temp_c=45.0, p_rated_kw=1.5)
    assert r.efficiency is None and r.wasted_kwh_per_year is None
    assert r.stator_copper_w + r.core_friction_windage_w == r.input_power_w or \
        abs(r.stator_copper_w + r.core_friction_windage_w - r.input_power_w) < 0.2
    assert 0 < r.core_friction_windage_w < r.input_power_w          # never > input
    assert abs(r.specific_loss_w_per_kw - 423.2 / 1.5) < 0.1


def test_missing_power_refuses_and_missing_temp_skips_split():
    import pytest
    with pytest.raises(ValueError):
        analyse_uncoupled(230.0, 8.0, None, p_in_w=None)
    r = analyse_uncoupled(230.0, 8.0, 0.2, r_cold_ohm=2.2, winding_temp_c=None)
    assert r.stator_copper_w is None and r.core_friction_windage_w is None


def test_register_eq35_passes():
    assert verify_EQ35().all_ok


def test_uncoupled_screen_never_runs_loaded_efficiency(qapp, tmp_path, monkeypatch):
    from tests.test_d136_energise_state import _screen
    ts, _ = _screen(tmp_path, monkeypatch)
    assert ts.nameplate.has_pump is False                         # default = uncoupled
    ts.engine.ctx.r_meas_ohm = 2.2
    rows = [[t, 229.3, 8.88, 423.2, 0.21, 44.0, 45.0, 43.0] for t in range(30)]
    ts._write_loaded_waste_from_rows(rows)
    assert (ts.mf.base / "operational_loss.json").exists()
    assert not (ts.mf.base / "waste_loaded.json").exists()
