"""PART D — thermal_attribution + thermal_dynamics + cycle-trend."""
import numpy as np

from app.thermal_attribution import compute_attribution
from app.thermal_dynamics import (
    C_EFF_MIXED_MOTOR_J_PER_KG_K, LIMITATION_NOTE,
    fit_probe, thermal_input_power, _exp_model,
)
from app.cycling_test import CycleSample, detect_cycle_trend


# ─── D3: sum-to-zero identity ────────────────────────────────────────────────
def test_attribution_sum_to_zero_identity():
    """PART D3 mandate: |Σθ| < 1e-9 for arbitrary inputs (EQ-21)."""
    for case in [(12.0, 8.0, -1.25), (0.0, 0.0, 0.0),
                 (-3.0, 20.0, 5.0), (0.001, -1000.0, 500.0)]:
        r = compute_attribution(*case)
        assert r.sum_check < 1e-9, (case, r.sum_check)


def test_attribution_flags_small_fleet():
    r = compute_attribution(5.0, 3.0, 2.0, fleet_size=3)
    assert "no absolute verdicts" in r.scope_note.lower()


def test_cei_range():
    """CEI = 1 when T_fan == mean(T_cable, T_shaft); 0 when T_fan == T_amb."""
    r = compute_attribution(5.0, 5.0, 5.0,
                            T_fan_end=45.0, T_shaft_end=45.0,
                            T_cable_end=45.0, T_ambient=25.0)
    assert abs(r.cei - 1.0) < 1e-9
    r0 = compute_attribution(5.0, 5.0, 5.0,
                             T_fan_end=25.0, T_shaft_end=50.0,
                             T_cable_end=40.0, T_ambient=25.0)
    assert abs(r0.cei) < 1e-9


# ─── D4: exponential fit + short-window refusal ──────────────────────────────
def test_exp_fit_recovers_params():
    rng = np.random.default_rng(42)
    t = np.linspace(0, 900.0, 60)
    T = _exp_model(t, 25.0, 60.0, 300.0) + rng.normal(0, 0.5, size=t.size)
    fit = fit_probe("T_cable", t, T)
    assert fit.refused_reason is None, fit.refused_reason
    assert abs(fit.dT_infty_c - 60.0) < 3.0
    assert abs(fit.tau_s - 300.0) < 30.0
    assert fit.r_squared > 0.95


def test_exp_fit_refuses_short_window():
    rng = np.random.default_rng(1)
    tau = 300.0
    t = np.linspace(0, 100.0, 20)             # window/τ ≈ 0.33
    T = _exp_model(t, 25.0, 60.0, tau) + rng.normal(0, 0.5, size=t.size)
    fit = fit_probe("T_cable", t, T)
    assert fit.refused_reason is not None
    assert "shorter than one thermal time constant" in fit.refused_reason
    assert fit.dT_infty_c is None


# ─── D5: P_in_thermal + limitation carried in every output ──────────────────
def test_thermal_input_power_and_limitation():
    rng = np.random.default_rng(0)
    t = np.linspace(0, 1800.0, 80)
    T = _exp_model(t, 25.0, 60.0, 300.0) + rng.normal(0, 0.3, size=t.size)
    fit = fit_probe("T_cable", t, T)
    rpt = thermal_input_power(m_motor_kg=15.0, fit=fit,
                              p_in_electrical_w=800.0)
    # m·c·ΔT∞/τ = 15 · 500 · 60 / 300 = 1500 W ± noise
    assert 1400 < rpt.p_in_thermal_w < 1600
    assert rpt.limitation == LIMITATION_NOTE
    assert rpt.agreement_ratio > 1.5    # over-estimates given lumped assumption


def test_thermal_input_power_refused_when_fit_refused():
    rng = np.random.default_rng(1)
    t = np.linspace(0, 100.0, 15)
    T = _exp_model(t, 25.0, 60.0, 300.0) + rng.normal(0, 0.3, size=t.size)
    fit = fit_probe("T_cable", t, T)
    rpt = thermal_input_power(m_motor_kg=15.0, fit=fit,
                              p_in_electrical_w=800.0)
    assert rpt.p_in_thermal_w is None
    assert rpt.limitation == LIMITATION_NOTE   # limitation always carried


# ─── D7: cycle-trend detection ───────────────────────────────────────────────
def _cycle(n, i, h): return CycleSample(
    cycle_num=n, inrush_i_a=8.0, starting_pf_5s=0.3,
    steady_i_a=i, steady_pf=0.55, on_duration_s=30.0,
    housing_c_start=40.0 + h - 1, housing_c_end=40.0 + h,
)


def test_cycle_trend_flags_monotonic_rise():
    """Motor #2 pattern: 9.521 → 9.588 → 9.680 rising; housing also rising."""
    cycles = [_cycle(1, 9.521, 1.0),
              _cycle(2, 9.588, 2.5),
              _cycle(3, 9.680, 4.0),
              _cycle(4, 9.760, 5.5),
              _cycle(5, 9.850, 7.0)]
    t = detect_cycle_trend(cycles)
    assert t is not None
    assert t.both_rising
    assert t.thermal_runaway_flag
    assert "MONOTONIC RISE" in t.note


def test_cycle_trend_no_flag_when_flat():
    cycles = [_cycle(i, 9.5, 40.0) for i in range(1, 5)]
    t = detect_cycle_trend(cycles)
    assert t is not None
    assert not t.thermal_runaway_flag


def test_cycle_trend_none_when_few_cycles():
    cycles = [_cycle(1, 9.5, 40.0), _cycle(2, 9.6, 41.0)]
    assert detect_cycle_trend(cycles) is None
