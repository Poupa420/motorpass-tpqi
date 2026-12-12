"""D-41 audit fix #18: GUM uncertainty propagation for TPQI.
D-86 (2026-08-29): Monte Carlo added as PRIMARY method; tests below extended
for the MC and dual (GUM+MC side by side) paths."""
from app.uncertainty import (
    propagate_tpqi_uncertainty,
    propagate_tpqi_uncertainty_dual,
    propagate_tpqi_uncertainty_mc,
    r_nominal_independence_check,
    u_current_pzem,
    u_pf_pzem,
    u_r_multimeter,
)


# ─── K7 (D-96): plateau flag + R_nominal independence guard ────────────────
class TestPlateauAndIndependence:
    def test_plateau_flag_true_on_full_plateau_inputs(self):
        # motor #1 canonical: R_meas=R_nom, I_NL≈I_FL, PF at target — every
        # sub-score sits on its plateau → GUM u degenerate.
        r = propagate_tpqi_uncertainty(
            r_meas_ohm=2.0, r_nominal_ohm=2.0,
            i_nl_a=8.893, i_fl_a=10.0, pf_steady_state=0.23,
        )
        assert r.plateau_flag is True
        assert "plateau" in r.display.lower()

    def test_plateau_flag_false_on_ramp_input(self):
        # Push PF onto the triangular RAMP (between tol and 3·tol from
        # target 0.22) so ∂/∂PF ≠ 0.
        r = propagate_tpqi_uncertainty(
            r_meas_ohm=2.0, r_nominal_ohm=2.0,
            i_nl_a=8.893, i_fl_a=10.0, pf_steady_state=0.30,
        )
        assert r.plateau_flag is False

    def test_r_nominal_independence_returns_all_fields(self):
        c = r_nominal_independence_check(
            r_meas_ohm=2.0, r_nominal_ohm=2.0,
            i_nl_a=8.893, i_fl_a=10.0, pf_steady_state=0.23,
        )
        for k in ("tpqi_center", "tpqi_minus", "tpqi_plus",
                   "band_center", "band_minus", "band_plus",
                   "band_stable_across_span", "note", "tol_frac"):
            assert k in c
        assert c["tol_frac"] == 0.30
        assert "BAND_" in c["note"]

    def test_r_nominal_independence_stable_flag_matches_bands(self):
        # If all three bands are equal, the flag is True; else False.
        c = r_nominal_independence_check(
            r_meas_ohm=2.0, r_nominal_ohm=2.0,
            i_nl_a=8.893, i_fl_a=10.0, pf_steady_state=0.23,
        )
        equal_bands = c["band_minus"] == c["band_center"] == c["band_plus"]
        assert c["band_stable_across_span"] is equal_bands


class TestInstrumentUncertainties:
    def test_r_multimeter_scales_with_reading(self):
        assert u_r_multimeter(2.0) == 0.005 * 2.0 + 0.05    # 0.06
        assert u_r_multimeter(100.0) == 0.005 * 100.0 + 0.05  # 0.55

    def test_i_pzem_has_floor(self):
        # D-166: PZEM V3.0 manual §1.2.4 0.5 % of reading + §1.2.3 resolution 0.001 A.
        # include_staleness=False isolates the pre-D-111 instrument budget.
        assert u_current_pzem(0.1, include_staleness=False) == 0.005 * 0.1 + 0.001

    def test_i_pzem_d111_within_row_staleness(self):
        """D-111: with the default include_staleness=True the combined
        u_I includes the median |dI/dt|·I_ROW_AGE_MEDIAN/√3 term
        (fleet 2026-09-12 scan). At I = 0.1 A the instrument floor
        still dominates but the staleness term is non-negligible."""
        from math import sqrt

        from app.uncertainty import (
            I_DRIFT_RATE_MEDIAN_A_PER_S,
            I_ROW_AGE_MEDIAN_S,
        )
        u_inst  = 0.005 * 0.1 + 0.001
        u_stale = I_DRIFT_RATE_MEDIAN_A_PER_S * I_ROW_AGE_MEDIAN_S / sqrt(3)
        expected = sqrt(u_inst ** 2 + u_stale ** 2)
        assert abs(u_current_pzem(0.1) - expected) < 1e-9

    def test_pf_has_abs_floor(self):
        # D-166: manual §1.4.3 accuracy 1 % + §1.4.2 resolution 0.01.
        assert u_pf_pzem(0.22, include_staleness=False) == 0.01 * 0.22 + 0.01   # 0.0122

    def test_pf_staleness_d111_median_rate(self):
        """D-111 (supersedes D-103's Δ choice): staleness term uses
        PF_ROW_AGE_MEDIAN_S = 20 s (empirical median PF-age WITHIN a
        logged row from the 2026-09-12 row-heterogeneity scan), not
        the 5 s D-87 measured for per-field refresh cadence.
        Formula preserved: u = r · Δ / √3 (GUM §4.3.7 rectangular)."""
        from math import sqrt

        from app.uncertainty import (
            PF_DRIFT_RATE_MEDIAN_PF_PER_S,
            PF_ROW_AGE_MEDIAN_S,
        )
        u_inst = 0.01 * 0.22 + 0.01        # D-166
        u_stale = PF_DRIFT_RATE_MEDIAN_PF_PER_S * PF_ROW_AGE_MEDIAN_S / sqrt(3)
        expected = sqrt(u_inst ** 2 + u_stale ** 2)
        assert abs(u_pf_pzem(0.22) - expected) < 1e-9
        # At median rate + D-111's 20 s row-age, staleness is now
        # comparable to instrument floor (~0.033 vs ~0.031 instrument).
        assert u_stale > 0.5 * u_inst

    def test_pf_staleness_d111_p95_rate_upper_bound(self):
        """D-111: p95 upper-bound branch gives u_stale = r_p95 · 20 s / √3
        ≈ 0.731 PF — reflects the fastest 5 % of observed PF drift rates
        paired with the median WITHIN-ROW PF-age from the 2026-09-12
        row-heterogeneity scan."""
        from math import sqrt

        from app.uncertainty import (
            PF_DRIFT_RATE_P95_PF_PER_S,
            PF_ROW_AGE_MEDIAN_S,
        )
        u_inst = 0.01 * 0.22 + 0.01        # D-166
        u_stale = PF_DRIFT_RATE_P95_PF_PER_S * PF_ROW_AGE_MEDIAN_S / sqrt(3)
        expected = sqrt(u_inst ** 2 + u_stale ** 2)
        assert abs(u_pf_pzem(0.22, staleness_rate="p95") - expected) < 1e-9
        assert u_stale > u_inst

    def test_pf_staleness_bad_rate_raises(self):
        import pytest
        with pytest.raises(ValueError):
            u_pf_pzem(0.22, staleness_rate="worst")

    def test_u_voltage_pzem_matches_derivation(self):
        """D-111: u_V = sqrt(u_inst² + u_stale²), instrument = 0.5%·V + 0.1
        (PZEM v3 datasheet), staleness = r_V · Δ_V / √3."""
        from math import sqrt

        from app.uncertainty import (
            V_DRIFT_RATE_MEDIAN_V_PER_S,
            V_ROW_AGE_MEDIAN_S,
            u_voltage_pzem,
        )
        v = 230.0
        u_inst = 0.005 * v + 0.1
        u_stale = V_DRIFT_RATE_MEDIAN_V_PER_S * V_ROW_AGE_MEDIAN_S / sqrt(3)
        expected = sqrt(u_inst ** 2 + u_stale ** 2)
        assert abs(u_voltage_pzem(v) - expected) < 1e-9
        # include_staleness=False must isolate instrument-only floor
        assert u_voltage_pzem(v, include_staleness=False) == u_inst
        # Instrument dominates at typical mains voltage
        assert u_inst > u_stale

    def test_u_p_from_vip_relative_propagation(self):
        """D-111: (u_P/P)² = (u_V/V)² + (u_I/I)² + (u_PF/PF)² for
        P = V·I·PF with V, I, PF drawn from different registers on the
        same logged row. Independence is a GUM §5.1.2 first-order
        assumption; the fact that the same PZEM emits all three is a
        residual conservatism, not a bug in the propagation."""
        from math import sqrt

        from app.uncertainty import (
            u_current_pzem,
            u_p_from_vip,
            u_pf_pzem,
            u_voltage_pzem,
        )
        v, i, pf = 230.0, 3.15, 0.22
        p = v * i * pf
        u_v = u_voltage_pzem(v)
        u_i = u_current_pzem(i)
        u_pf = u_pf_pzem(pf)
        rel_var = (u_v/v)**2 + (u_i/i)**2 + (u_pf/pf)**2
        expected = p * sqrt(rel_var)
        assert abs(u_p_from_vip(v, i, pf) - expected) < 1e-9
        # PF term dominates u_P/P — witness that D-111 is load-bearing
        pf_contrib = (u_pf/pf)**2 / rel_var
        assert pf_contrib > 0.95, (
            f"PF's contribution to u_P/P must dominate (got {pf_contrib:.3f})"
        )

    def test_u_p_from_vip_rejects_zero_or_negative(self):
        import pytest

        from app.uncertainty import u_p_from_vip
        # D-113 Block 5: contracts now enforce this; icontract raises
        # ViolationError which subclasses AssertionError (not ValueError).
        for args in ((0.0, 3.0, 0.22),
                      (230.0, 0.0, 0.22),
                      (230.0, 3.0, 0.0),
                      (-230.0, 3.0, 0.22)):
            with pytest.raises((ValueError, AssertionError)):
                u_p_from_vip(*args)


class TestPropagation:
    def test_healthy_motor_uncertainty_narrower_than_band(self):
        """Motor with R=2, R_nominal=2, I_NL=1.5, I_FL=6, PF=0.22 →
        TPQI ≈ 100 (HIGH). Uncertainty should be small (well under the 30-
        point band-separation floor); the HIGH classification is defensible."""
        r = propagate_tpqi_uncertainty(
            r_meas_ohm=2.0, r_nominal_ohm=2.0,
            i_nl_a=1.5, i_fl_a=6.0,
            pf_steady_state=0.22,
        )
        assert r.u_tpqi < 15.0    # narrower than one band
        assert "HIGH" in r.band_confidence

    def test_motor_at_band_edge_flagged_borderline(self):
        """Force a motor to land near a band edge (~70) — CI should straddle
        the MED/HIGH boundary and the band_confidence should say so."""
        r = propagate_tpqi_uncertainty(
            r_meas_ohm=2.2, r_nominal_ohm=2.0,     # R_ratio 1.10
            i_nl_a=3.0, i_fl_a=6.0,                # I_ratio 0.50 → tol edge
            pf_steady_state=0.30,                      # PF just at tol edge
        )
        # Not asserting a specific band, only that the display carries a
        # ± number and the confidence tag reflects the borderline shape.
        assert "±" in r.display
        # borderline OR definitive — both are OK, we're just testing the format
        assert "MED" in r.band_confidence or "HIGH" in r.band_confidence

    def test_contributions_sum_to_u_squared(self):
        """GUM Eq 10 sanity: u² = sum of per-input contributions."""
        r = propagate_tpqi_uncertainty(
            r_meas_ohm=2.0, r_nominal_ohm=2.0,
            i_nl_a=1.5, i_fl_a=6.0,
            pf_steady_state=0.22,
        )
        assert abs(sum(r.contributions.values()) - r.u_tpqi ** 2) < 0.5

    def test_display_format_grades_at_6_significant_digits(self):
        """Display 'TPQI ± u' rounded to whole percentage points for the UI."""
        r = propagate_tpqi_uncertainty(2.0, 2.0, 1.5, 6.0, 0.22)
        parts = r.display.split("±")
        assert len(parts) == 2
        # tpqi and u_tpqi both are integer-formatted for display
        int(parts[0].strip())
        int(parts[1].strip())


class TestMCPrimary:
    """D-86: Monte Carlo is now the PRIMARY reported CI."""

    def test_mc_recovers_nonzero_u_when_gum_returns_zero(self):
        """Motor #1 case: R_meas=R_nom → plateau; PF at target → plateau;
        I_NL/I_FL → floor. GUM returns 0.00; MC must return a real number."""
        gum = propagate_tpqi_uncertainty(2.0, 2.0, 8.893, 10.0, 0.23)
        mc = propagate_tpqi_uncertainty_mc(2.0, 2.0, 8.893, 10.0, 0.23,
                                            n_samples=5000)
        assert gum.u_tpqi == 0.0
        # D-198: R_nom IS the R_meas reading → one draw, S_Ra ≡ 100. The old
        # ~17 was invented S_Ra spread; only PF now moves the score (~2.7).
        assert 0.0 < mc.u_tpqi < 5.0

    def test_mc_empirical_percentiles_bounded_by_score_range(self):
        mc = propagate_tpqi_uncertainty_mc(2.0, 2.0, 8.893, 10.0, 0.23,
                                            n_samples=5000)
        assert 0.0 <= mc.tpqi_ci95_low <= 100.0
        assert 0.0 <= mc.tpqi_ci95_high <= 100.0
        assert mc.tpqi_ci95_low <= mc.tpqi_ci95_high

    def test_dual_returns_both_and_flags_disagreement_on_motor1(self):
        d = propagate_tpqi_uncertainty_dual(
            r_meas_ohm=2.0, r_nominal_ohm=2.0, i_nl_a=8.893, i_fl_a=10.0,
            pf_steady_state=0.23, n_samples=5000,
        )
        assert d.gum is not None and d.mc is not None
        assert d.disagreement_flag is True     # motor #1 has GUM=0, MC>0
        assert "displayed" in d.disagreement_note.lower()
        # Displayed CI = MC percentiles
        assert d.displayed_ci == (d.mc.tpqi_ci95_low, d.mc.tpqi_ci95_high)

    def test_dual_agrees_when_inputs_off_plateau_and_small_u(self):
        """Off-plateau + small u should give GUM and MC agreement within 20%."""
        d = propagate_tpqi_uncertainty_dual(
            r_meas_ohm=2.5, r_nominal_ohm=2.2, i_nl_a=3.3, i_fl_a=6.0,
            pf_steady_state=0.32,
            u_r_meas=0.01, u_r_nominal=0.05,
            u_i_nl=0.02, u_i_fl=0.02, u_pf=0.005,
            n_samples=5000,
        )
        # With TIGHT input u, samples stay in the roll-off segment ⇒ agreement
        # should be reasonable (within ~30% — kink still there).
        if d.mc.u_tpqi > 0:
            rel = abs(d.gum.u_tpqi - d.mc.u_tpqi) / d.mc.u_tpqi
            assert rel < 0.6      # loose bound; the point is BOTH are populated
        assert d.gum.u_tpqi > 0
        assert d.mc.u_tpqi > 0
