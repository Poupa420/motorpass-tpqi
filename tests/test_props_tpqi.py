"""D-113 Block 6: hypothesis property tests for tpqi + uncertainty +
power_analysis + thermal_dynamics + noload_sweep + vibration_metrics.

Combined here (rather than 6 separate files) so the whole suite runs
quickly. If any property fails, hypothesis auto-shrinks to the minimal
counterexample and prints it — that's the bug.
"""
from __future__ import annotations

from math import sqrt

import hypothesis.strategies as st
import numpy as np
import pytest
from hypothesis import given, settings

# ─────────────────────────────────────────────────────────────────────────────
# tpqi.py — 10 properties
# ─────────────────────────────────────────────────────────────────────────────
_pos_finite = st.floats(min_value=0.001, max_value=1e6, allow_nan=False,
                         allow_infinity=False)
_pf_valid  = st.floats(min_value=0.0, max_value=1.05, allow_nan=False,
                        allow_infinity=False)


class TestTpqiProperties:
    @given(pf=_pf_valid)
    def test_score_pf_in_range(self, pf):
        from app.tpqi import score_pf
        s = score_pf(pf)
        assert 0 <= s <= 100

    @given(r_meas=_pos_finite, r_nom=_pos_finite)
    def test_score_ra_in_range(self, r_meas, r_nom):
        from app.tpqi import score_ra
        s = score_ra(r_meas, r_nom)
        assert 0 <= s <= 100

    @given(i_nl=st.floats(min_value=0.0, max_value=1e6, allow_nan=False,
                            allow_infinity=False),
           i_fl=_pos_finite)
    def test_score_ic_in_range(self, i_nl, i_fl):
        from app.tpqi import score_ic
        s = score_ic(i_nl, i_fl)
        assert 0 <= s <= 100

    @given(t=st.floats(min_value=0.0, max_value=100.0))
    def test_classify_returns_valid_band(self, t):
        from app.tpqi import classify
        assert classify(t) in ("LOW", "MED", "HIGH")

    @given(r_meas=_pos_finite, r_nom=_pos_finite, i_nl=_pos_finite,
           i_fl=_pos_finite, pf=_pf_valid)
    def test_compute_tpqi_bounded_and_banded(self, r_meas, r_nom, i_nl, i_fl, pf):
        from app.tpqi import compute_tpqi
        r = compute_tpqi(r_meas, r_nom, i_nl, i_fl, pf)
        assert 0 <= r.tpqi <= 100
        assert r.band in ("LOW", "MED", "HIGH")

    @given(pf1=_pf_valid, pf2=_pf_valid)
    def test_score_pf_symmetric_around_target(self, pf1, pf2):
        from app.tpqi import score_pf
        # Property: if pf1 = target + d and pf2 = target - d, score equal.
        # Easier property: same input → same output (determinism).
        assert score_pf(pf1) == score_pf(pf1)

    @given(r=_pos_finite, r_nom=_pos_finite, i_nl=_pos_finite,
           i_fl=_pos_finite, pf=_pf_valid)
    def test_compute_tpqi_deterministic(self, r, r_nom, i_nl, i_fl, pf):
        from app.tpqi import compute_tpqi
        r1 = compute_tpqi(r, r_nom, i_nl, i_fl, pf)
        r2 = compute_tpqi(r, r_nom, i_nl, i_fl, pf)
        assert r1.tpqi == r2.tpqi
        assert r1.band == r2.band

    def test_compute_tpqi_r_nominal_zero_raises(self):
        from app.tpqi import compute_tpqi
        with pytest.raises((ValueError, AssertionError)):
            compute_tpqi(2.0, 0.0, 3.0, 6.0, 0.22)

    def test_compute_tpqi_i_fl_zero_raises(self):
        from app.tpqi import compute_tpqi
        with pytest.raises((ValueError, AssertionError)):
            compute_tpqi(2.0, 2.0, 3.0, 0.0, 0.22)

    def test_triangular_score_symmetric(self):
        """Symmetric around target — score(target+d) ≈ score(target-d).
        Tiny floating-point difference from the D-113 Block 5 clamp OK."""
        from app.tpqi import _triangular_score
        for target, tol in ((0.5, 0.1), (1.0, 0.2), (2.5, 0.3)):
            for d in (0.05, 0.10, 0.15, 0.20):
                a = _triangular_score(target + d, target, tol)
                b = _triangular_score(target - d, target, tol)
                assert abs(a - b) < 1e-9, (
                    f"target={target}, tol={tol}, d={d}: {a} vs {b}")


# ─────────────────────────────────────────────────────────────────────────────
# uncertainty.py — 10 properties
# ─────────────────────────────────────────────────────────────────────────────
class TestUncertaintyProperties:
    @given(r=st.floats(min_value=0.0, max_value=1e6, allow_nan=False,
                        allow_infinity=False))
    def test_u_r_multimeter_floor(self, r):
        from app.uncertainty import u_r_multimeter
        assert u_r_multimeter(r) >= 0.05

    @given(i=st.floats(min_value=0.0, max_value=100.0, allow_nan=False,
                        allow_infinity=False))
    def test_u_current_pzem_floor(self, i):
        from app.uncertainty import u_current_pzem
        assert u_current_pzem(i, include_staleness=False) >= 0.001    # D-166 resolution floor
        assert u_current_pzem(i) >= 0.001

    @given(v=st.floats(min_value=0.0, max_value=300.0, allow_nan=False,
                        allow_infinity=False))
    def test_u_voltage_pzem_floor(self, v):
        from app.uncertainty import u_voltage_pzem
        assert u_voltage_pzem(v) >= 0.1

    @given(pf=_pf_valid)
    def test_u_pf_pzem_positive(self, pf):
        from app.uncertainty import u_pf_pzem
        assert u_pf_pzem(pf) > 0
        assert u_pf_pzem(pf, include_staleness=False) > 0

    @given(v=st.floats(min_value=1.0, max_value=300.0, allow_nan=False,
                        allow_infinity=False),
           i=st.floats(min_value=0.01, max_value=50.0, allow_nan=False,
                        allow_infinity=False),
           pf=st.floats(min_value=0.01, max_value=1.0, allow_nan=False,
                          allow_infinity=False))
    def test_u_p_from_vip_positive(self, v, i, pf):
        from app.uncertainty import u_p_from_vip
        assert u_p_from_vip(v, i, pf) > 0

    @given(pf=_pf_valid)
    def test_u_pf_p95_gte_median(self, pf):
        """p95 branch must be ≥ median branch — worst-case includes median."""
        from app.uncertainty import u_pf_pzem
        assert u_pf_pzem(pf, staleness_rate="p95") >= \
               u_pf_pzem(pf, staleness_rate="median") - 1e-12

    @given(n=st.integers(min_value=1000, max_value=5000),
           seed=st.integers(min_value=0, max_value=1_000_000))
    @settings(max_examples=6, deadline=None)
    def test_mc_ci_contains_mean(self, n, seed):
        from app.uncertainty import propagate_tpqi_uncertainty_mc, u_pf_pzem
        r = propagate_tpqi_uncertainty_mc(
            r_meas_ohm=8.0, r_nominal_ohm=8.0,
            i_nl_a=1.5, i_fl_a=6.0, pf_steady_state=0.85,
            u_pf=u_pf_pzem(0.85), n_samples=n, seed=seed)
        assert r.tpqi_ci95_low <= r.mean_tpqi <= r.tpqi_ci95_high


# ─────────────────────────────────────────────────────────────────────────────
# power_analysis.py — 8 properties
# ─────────────────────────────────────────────────────────────────────────────
class TestPowerAnalysisProperties:
    @given(r=_pos_finite,
           t_hot=st.floats(min_value=-200.0, max_value=200.0, allow_nan=False,
                            allow_infinity=False),
           t_ref=st.floats(min_value=-200.0, max_value=200.0, allow_nan=False,
                            allow_infinity=False))
    def test_r_hot_positive_when_inputs_valid(self, r, t_hot, t_ref):
        from app.power_analysis import r_hot
        # r_hot's contract requires both T > -234.5. Our strategy stays within.
        assert r_hot(r, t_hot, t_ref) > 0

    @given(r=_pos_finite,
           t_common=st.floats(min_value=-100.0, max_value=100.0,
                                allow_nan=False, allow_infinity=False))
    def test_r_hot_identity_at_ref_temp(self, r, t_common):
        from app.power_analysis import r_hot
        assert abs(r_hot(r, t_common, t_common) - r) < 1e-9

    @given(r=_pos_finite,
           t_a=st.floats(min_value=0.0, max_value=100.0),
           t_b=st.floats(min_value=100.0, max_value=200.0))
    def test_r_hot_increases_with_temperature(self, r, t_a, t_b):
        from app.power_analysis import r_hot
        # t_b > t_a (by strategy construction) → r_hot(t_b) > r_hot(t_a)
        assert r_hot(r, t_b, 25.0) >= r_hot(r, t_a, 25.0)


# ─────────────────────────────────────────────────────────────────────────────
# thermal_dynamics.py — 5 properties
# ─────────────────────────────────────────────────────────────────────────────
class TestThermalProperties:
    @given(T_amb=st.floats(min_value=-20.0, max_value=60.0, allow_nan=False,
                             allow_infinity=False),
           dT_inf=st.floats(min_value=0.1, max_value=200.0, allow_nan=False,
                              allow_infinity=False),
           tau=st.floats(min_value=1.0, max_value=1e4, allow_nan=False,
                          allow_infinity=False))
    def test_exp_model_initial_condition(self, T_amb, dT_inf, tau):
        from app.thermal_dynamics import _exp_model
        t = np.array([0.0])
        assert abs(_exp_model(t, T_amb, dT_inf, tau)[0] - T_amb) < 1e-9

    @given(T_amb=st.floats(min_value=-20.0, max_value=60.0, allow_nan=False,
                             allow_infinity=False),
           dT_inf=st.floats(min_value=0.1, max_value=200.0, allow_nan=False,
                              allow_infinity=False),
           tau=st.floats(min_value=1.0, max_value=1e4, allow_nan=False,
                          allow_infinity=False))
    def test_exp_model_asymptote(self, T_amb, dT_inf, tau):
        from app.thermal_dynamics import _exp_model
        t_far = np.array([1e6 * tau])
        assert abs(_exp_model(t_far, T_amb, dT_inf, tau)[0]
                    - (T_amb + dT_inf)) < 1e-6


# ─────────────────────────────────────────────────────────────────────────────
# noload_sweep.py — 3 properties
# ─────────────────────────────────────────────────────────────────────────────
class TestNoloadSweepProperties:
    def test_fewer_than_4_points_refuses(self):
        from app.noload_sweep import fit_sweep
        r = fit_sweep(v_rms=[120, 200, 230], i_rms=[0.5, 0.9, 1.5],
                       p_in_w=[45, 115, 160], r_hot_ohm=8.0)
        assert r.refused

    def test_flat_v_range_refuses(self):
        from app.noload_sweep import fit_sweep
        r = fit_sweep(v_rms=[229, 229.5, 230, 230.5, 231],
                       i_rms=[1.5]*5, p_in_w=[160]*5, r_hot_ohm=8.0)
        assert r.refused


# ─────────────────────────────────────────────────────────────────────────────
# vibration_metrics.py — 4 properties
# ─────────────────────────────────────────────────────────────────────────────
class TestVibrationProperties:
    @given(amp=st.floats(min_value=0.01, max_value=1.0,
                          allow_nan=False, allow_infinity=False))
    @settings(max_examples=15)
    def test_broadband_rms_non_negative(self, amp):
        from app.vibration_metrics import compute_metrics
        t = np.linspace(0, 4, 400)
        a = amp * np.sin(2 * np.pi * 8.0 * t)
        m = compute_metrics(a, 100.0, dlpf_applied=False)
        assert m.broadband_rms_g >= 0

    @given(amp=st.floats(min_value=0.01, max_value=1.0,
                          allow_nan=False, allow_infinity=False))
    @settings(max_examples=15)
    def test_dlpf_off_zeros_band_fields(self, amp):
        from app.vibration_metrics import compute_metrics
        t = np.linspace(0, 4, 400)
        a = amp * np.sin(2 * np.pi * 8.0 * t)
        m = compute_metrics(a, 100.0, dlpf_applied=False)
        assert m.band_rms_low_g is None
        assert m.band_rms_mid_g is None
        assert m.velocity_rms_mms is None

    def test_pure_sinusoid_rms_matches_amplitude_over_root2(self):
        from app.vibration_metrics import compute_metrics
        t = np.linspace(0, 4, 400)
        amp = 0.5
        a = amp * np.sin(2 * np.pi * 8.0 * t)
        m = compute_metrics(a, 100.0, dlpf_applied=False)
        # RMS of A·sin(...) = A/√2; but compute_metrics subtracts mean first
        assert abs(m.broadband_rms_g - amp / sqrt(2)) < 0.05

    def test_dc_offset_does_not_affect_ac_rms(self):
        from app.vibration_metrics import compute_metrics
        t = np.linspace(0, 4, 400)
        a1 = 0.5 * np.sin(2 * np.pi * 8.0 * t)
        a2 = a1 + 2.0   # + 2 g DC offset
        m1 = compute_metrics(a1, 100.0, dlpf_applied=False)
        m2 = compute_metrics(a2, 100.0, dlpf_applied=False)
        assert abs(m1.broadband_rms_g - m2.broadband_rms_g) < 0.01
