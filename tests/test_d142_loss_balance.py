"""D-142: loaded-loss segregation follows EQ-12 with no silent clamp.

The code computed total = min(P_cu + P_const, P_in): an impossible energy
balance (segregated losses > measured input — inconsistent/stale inputs)
was stored as efficiency 0.0 "POOR" with a kWh/yr figure, as if measured.
"""
import pytest

from app.power_analysis import analyse_loaded


def test_impossible_energy_balance_is_not_efficiency_zero():
    # Motor #1's stored inputs: 175.5 W copper + 524.1 W constant > 467.4 W input.
    r = analyse_loaded(v_v=230.4, i_a=8.82, pf=0.23, r_cold_ohm=2.0, t_hot_c=52.5,
                       p_no_load_w=524.1, p_in_w=467.4)
    assert r.total_loss_w == pytest.approx(r.copper_loss_w + r.constant_loss_w, abs=0.11)   # EQ-12, no clamp
    assert r.efficiency is None and r.estimated_output_w is None and r.wasted_kwh_per_year is None
    assert r.efficiency_band == "INCONSISTENT"
    assert any("exceed" in v for v in r.verdicts)


def test_consistent_balance_follows_eq12():
    r = analyse_loaded(v_v=230.0, i_a=9.0, pf=0.8, r_cold_ohm=2.0, t_hot_c=50.0,
                       p_no_load_w=300.0, p_in_w=1656.0)
    loss = r.copper_loss_w + r.constant_loss_w
    assert r.efficiency == pytest.approx((1656.0 - loss) / 1656.0, abs=1e-3)
    assert r.wasted_kwh_per_year == pytest.approx(loss * r.assumed_hours_per_year / 1000.0, abs=0.2)


def test_no_measured_input_is_insufficient_not_zero():
    r = analyse_loaded(v_v=0.0, i_a=0.0, pf=0.0, r_cold_ohm=2.0, t_hot_c=40.0, p_no_load_w=300.0)
    assert r.efficiency is None and r.efficiency_band == "INSUFFICIENT_DATA"


def test_method_note_states_the_equations_actually_used():
    r = analyse_loaded(v_v=230.0, i_a=9.0, pf=0.8, r_cold_ohm=2.0, t_hot_c=50.0, p_no_load_w=300.0)
    assert "COPPER_TEMP_COEFF" not in r.method_note and "EQ-09" in r.method_note and "EQ-12" in r.method_note
