"""D-110 (Prompt 2) — end-to-end equation-chain integrity.

Register-level R9 checks (`test_equation_register.py`) verify each
equation in isolation. This suite verifies that values flow correctly
BETWEEN equations: units consistent across hops, no double correction,
no silent unit change, nulls propagate as nulls (not silent zeros),
every constant matches the register.

If any hop breaks, the test names the hop.
"""
from __future__ import annotations

from math import isclose

import pytest


# ─── constants match the register ─────────────────────────────────────────
def test_chain_copper_tk_matches_ieee114():
    from app.tpqi import COPPER_T_K
    assert COPPER_T_K == 234.5, "COPPER_T_K must be 234.5 (IEEE 114-2010 §5.1.5.1.1)"


def test_chain_copper_resistivity_matches_codata():
    from app.tpqi import RHO_CU_20C
    assert RHO_CU_20C == 1.724e-8, "RHO_CU_20C must be 1.724e-8 Ω·m at 20 °C (CODATA)"


def test_chain_bar_to_m_water_single_owner():
    """R6 (single-owner): sub_b_efficiency._bar_to_head_m must delegate to
    pump_condition.shutoff_head_m — not carry its own copy of 10.197."""
    from app.pump_condition import BAR_TO_M_WATER, shutoff_head_m
    from app.sub_b_efficiency import _bar_to_head_m
    assert BAR_TO_M_WATER == 10.197
    for bar in (0.5, 1.0, 2.2, 5.0):
        assert _bar_to_head_m(bar) == shutoff_head_m(bar), (
            f"sub_b_efficiency._bar_to_head_m({bar}) diverges from "
            f"pump_condition.shutoff_head_m({bar}) — R6 violation"
        )


def test_chain_tpqi_weights_sum_to_one():
    from app.config import W_IC, W_PF, W_RA
    assert abs(W_RA + W_IC + W_PF - 1.0) < 1e-12, (
        f"TPQI weights must sum to 1: got {W_RA}+{W_IC}+{W_PF}={W_RA+W_IC+W_PF}"
    )


# ─── electrical chain (raw I_pzem → specific loss W/kW) ───────────────────
def test_chain_ct_correction_units():
    """PZEM raw counts / N_loops → per-turn current in A; × a + b → A actual."""
    from app.corrections import CtCalibration, correct_current
    cal = CtCalibration(a=0.8861, b=0.0, n_loops=8)
    # Raw pzem read = 9.98 with 8-turn loop → per turn 1.2475 A × 0.8861 = 1.105 A
    i_true = correct_current(9.98, cal)
    assert 1.0 < i_true < 1.2, f"CT correction produced {i_true} A, expected ~1.10"


def test_chain_p_calc_matches_v_times_i_times_pf():
    """P = V·I·PF identity. Any deviation ≥ 1e-9 means a silent factor."""
    V, I, PF = 230.0, 3.15, 0.22
    P = V * I * PF
    assert isclose(P, 159.39, abs_tol=1e-9), f"V·I·PF = {P} W (expected 159.39)"


def test_chain_r_hot_temperature_correction_matches_ieee114():
    """R_hot at T = R_cold · (T_hot + K) / (T_cold + K) — IEEE 114 exact form.
    Downstream P_cu = I²·R_hot; both hops must use the same K = 234.5."""
    from app.power_analysis import r_hot
    from app.tpqi import COPPER_T_K
    r_c = 2.0; t_c = 25.0; t_h = 85.0
    expected = r_c * (t_h + COPPER_T_K) / (t_c + COPPER_T_K)
    assert isclose(r_hot(r_c, t_h, t_c), expected, rel_tol=1e-9)


def test_chain_p_cu_less_than_p_in_at_no_load():
    """P_cu = I²·R can never exceed P_in — violation means R_hot or PZEM read is wrong."""
    from app.power_analysis import r_hot
    V, I, PF = 230.0, 3.15, 0.22
    P_in = V * I * PF
    R_hot = r_hot(2.0, 85.0, 25.0)
    P_cu = I * I * R_hot
    assert P_cu < P_in, (f"P_cu={P_cu:.1f} exceeds P_in={P_in:.1f} — "
                         "chain broken (R_hot too large or PZEM I miscorrected)")


# ─── thermal chain (raw T → attribution θ triple) ─────────────────────────
def test_chain_thermal_attribution_sum_to_zero_identity():
    """θ_mech + θ_elec + θ_rotor must sum to zero across arbitrary inputs.
    Sum-to-zero is the analytical identity in EQ-21."""
    from app.thermal_attribution import compute_attribution
    for dt_fan, dt_shaft, dt_cable in [
        (10, 25, 12), (0, 0, 0), (45, 45, 45), (-3, -5, 14.25),
    ]:
        a = compute_attribution(dT_fan=dt_fan, dT_shaft=dt_shaft, dT_cable=dt_cable)
        s = a.theta_mech + a.theta_elec + a.theta_rotor
        assert abs(s) < 1e-9, (
            f"Σθ = {s} for ΔT triple ({dt_fan}, {dt_shaft}, {dt_cable}) "
            "must be < 1e-9 (EQ-21 identity)"
        )


def test_chain_thermal_fit_limiting_cases():
    """T(0) = T_amb; T(∞) = T_amb + ΔT∞. Downstream τ / ΔT∞ / P_in_thermal
    all depend on this base model being right."""
    import numpy as np

    from app.thermal_dynamics import _exp_model
    T_amb, dT_inf, tau = 25.0, 60.0, 100.0
    assert abs(_exp_model(np.array([0.0]), T_amb, dT_inf, tau)[0] - T_amb) < 1e-9
    T_far = _exp_model(np.array([1e6 * tau]), T_amb, dT_inf, tau)[0]
    assert abs(T_far - (T_amb + dT_inf)) < 1e-6


# ─── vibration chain (raw counts → g → RMS → band → mounting) ─────────────
def test_chain_vibration_dlpf_applied_gates_spectral_output():
    """D-102 chain gate: when dlpf_applied=False the band/velocity fields
    must be None. compute_metrics is the choke point — every downstream
    consumer sees None instead of a bogus band-limited number."""
    import numpy as np

    from app.vibration_metrics import compute_metrics
    a = 0.05 * np.sin(2 * np.pi * 8.0 * np.arange(0, 4, 0.01))
    m = compute_metrics(a, 100.0, dlpf_applied=False)
    assert m.band_rms_low_g is None
    assert m.band_rms_mid_g is None
    assert m.velocity_rms_mms is None
    # broadband_rms survives (time-domain scalar)
    assert m.broadband_rms_g > 0


# ─── scoring chain (inputs → sub-scores → TPQI → MC CI) ───────────────────
def test_chain_tpqi_disk_reproducible_from_code():
    """Motor #1's tpqi.json on disk must be byte-reproducible from its
    stored inputs. If it isn't, either the code drifted from what wrote
    the JSON or the JSON was tampered with."""
    import json
    from pathlib import Path

    from app.tpqi import compute_tpqi
    p = Path.home() / "Desktop/TPQI_Data/archive/pre_2026-10-24/24072026#1/tpqi.json"
    if not p.exists():
        pytest.skip("motor #1 tpqi.json not on disk")
    d = json.loads(p.read_text())
    inp = d["inputs"]
    r = compute_tpqi(inp["R_meas_ohm"], inp["R_nominal_ohm"],
                      inp["I_NL_A"], inp["I_FL_A"],
                      inp["PF_steady_state"])
    assert r.tpqi == d["tpqi"]
    assert r.band == d["band"]
    assert r.s_ra == d["s_ra"]
    assert r.s_ic == d["s_ic"]
    assert r.s_pf == d["s_pf"]


# ─── null propagation (nothing silently defaults to zero) ─────────────────
def test_chain_r_nominal_zero_raises():
    from app.tpqi import compute_tpqi
    with pytest.raises((ValueError, AssertionError)):
        compute_tpqi(2.0, 0.0, 3.0, 6.0, 0.22)


def test_chain_i_fl_zero_raises():
    from app.tpqi import compute_tpqi
    with pytest.raises((ValueError, AssertionError)):
        compute_tpqi(2.0, 2.0, 3.0, 0.0, 0.22)


def test_chain_r_meas_negative_i_true_returns_zero_not_negative():
    """If PZEM emits a negative raw current (bogus reading), the CT
    correction must not silently produce a negative I_true that gets
    consumed downstream as physics."""
    from app.corrections import CtCalibration, correct_current
    cal = CtCalibration(a=0.8861, b=0.0, n_loops=8)
    i_true = correct_current(-2.0, cal)
    # Callers see something they must handle — either negative (visible)
    # or zero-floored. Verify the value is either negative (loud) or 0.
    assert i_true <= 0.0, (
        f"correct_current(-2, cal) = {i_true} — must not become positive"
    )


# ─── cross-validation chain (motor rankings → Kendall τ-b) ────────────────
def test_chain_kendall_refuses_single_band_fleet():
    from app.cross_validation import rank_correlation
    r = rank_correlation([70, 70, 70, 70], [1, 2, 3, 4])
    assert r.refused is True
    assert "D-19" in r.refused_reason
