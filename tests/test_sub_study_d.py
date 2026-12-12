"""D-81 (PART G) — Sub-Study D expansion tests."""
import numpy as np

from app.sub_study_d import (
    IEC_60034_1_RISE_LIMITS_K,
    analyse_cooling_run, analyse_mounting_comparison,
    build_sub_study_d, three_point_verdict,
)
from app.thermal_dynamics import _exp_model


def _make_run(hA, m=15.0, c=500.0, P=200.0, tau_pad=3.0, noise=0.3, seed=0):
    rng = np.random.default_rng(seed)
    tau = m * c / hA
    dT_inf = P / hA
    t = np.linspace(0, tau_pad * tau, 60)
    T = _exp_model(t, 25.0, dT_inf, tau) + rng.normal(0, noise, size=t.size)
    return analyse_cooling_run(
        obstruction_level=f"hA={hA}", t_s=t, T_probe_c=T,
        t_ambient_c=25.0, m_motor_kg=m, p_in_electrical_w=P,
    )


def test_three_point_agrees_when_p_constant():
    """G2: hA halves at each level → τ doubles + ΔT∞ doubles → P = m·c·ΔT∞/τ
    stays the same. CV must be small (< 15%)."""
    runs = [_make_run(hA) for hA in (4.0, 2.0, 1.0)]
    cv, verdict = three_point_verdict(runs)
    assert cv is not None and cv < 15.0
    assert "AGREES" in verdict


def test_three_point_diverges_when_model_form_fails():
    """Contrived: two runs with wildly different P values → CV large →
    DIVERGES verdict, no silent averaging."""
    r1 = _make_run(hA=4.0, P=200.0)
    r2 = _make_run(hA=4.0, P=800.0, seed=1)
    r3 = _make_run(hA=4.0, P=100.0, seed=2)
    cv, verdict = three_point_verdict([r1, r2, r3])
    assert cv is not None and cv > 30.0
    assert "DIVERGES" in verdict


def test_three_point_refuses_when_fits_missing():
    """If both runs have refused fits (window too short), verdict says so."""
    # Very short window → ΔT∞ refused → P_thermal None → verdict = INSUFFICIENT
    rng = np.random.default_rng(3)
    t = np.linspace(0, 40.0, 20)
    T = _exp_model(t, 25.0, 60.0, 300.0) + rng.normal(0, 0.3, size=t.size)
    short_run = analyse_cooling_run(
        obstruction_level="short1", t_s=t, T_probe_c=T,
        t_ambient_c=25.0, m_motor_kg=15.0, p_in_electrical_w=200.0)
    cv, verdict = three_point_verdict([short_run])
    assert cv is None
    assert "INSUFFICIENT_DATA" in verdict


def test_iec_class_limit_gate_fires():
    """G1 safety gate: run that reaches Class F 105 K above 40 °C ambient
    should flip aborted_at_iec_limit=True at 145 °C housing."""
    # Feed T-final = 150 °C, ambient 40 °C → 110 K rise > 105 K
    r = analyse_cooling_run(
        obstruction_level="test",
        t_s=np.array([0.0, 300.0]), T_probe_c=np.array([50.0, 150.0]),
        t_ambient_c=40.0, m_motor_kg=15.0, p_in_electrical_w=200.0,
        iec_class="F",
    )
    assert r.aborted_at_iec_limit is True


def test_iec_class_limit_gate_does_not_fire_below_limit():
    r = analyse_cooling_run(
        obstruction_level="test",
        t_s=np.array([0.0, 300.0]), T_probe_c=np.array([50.0, 120.0]),
        t_ambient_c=40.0, m_motor_kg=15.0, p_in_electrical_w=200.0,
        iec_class="F",
    )
    assert r.aborted_at_iec_limit is False  # 80 K rise < 105 K


def test_iec_limits_come_from_standard_table():
    """Class B/F/H limits from IEC 60034-1 Table 7 (resistance method)."""
    assert IEC_60034_1_RISE_LIMITS_K == {"B": 80.0, "F": 105.0, "H": 125.0}


# ─── G3 mounting comparison ──────────────────────────────────────────────────
def test_mounting_ratio_stable_bounds():
    r, v = analyse_mounting_comparison(0.02, 0.024)
    assert abs(r - 1.2) < 0.01
    assert "STABLE" in v


def test_mounting_ratio_sensitive_bounds():
    r, v = analyse_mounting_comparison(0.02, 0.05)
    assert abs(r - 2.5) < 0.01
    assert "SENSITIVE" in v


def test_mounting_ratio_unstable_bounds():
    r, v = analyse_mounting_comparison(0.02, 0.08)
    assert r > 3.0
    assert "UNSTABLE" in v


def test_mounting_ratio_refuses_when_missing():
    r, v = analyse_mounting_comparison(None, 0.05)
    assert r is None
    assert "INSUFFICIENT_DATA" in v


# ─── Full report assembly ────────────────────────────────────────────────────
def test_full_sub_study_d_carries_limitation_note():
    runs = [_make_run(hA) for hA in (4.0, 2.0, 1.0)]
    r = build_sub_study_d("M1", 15.0, 200.0, runs, 0.02, 0.03)
    assert "housing thermocouples measure shell" in r.limitation.lower()
    assert r.p_thermal_agreement_verdict.startswith("AGREES")
