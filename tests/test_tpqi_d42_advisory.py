"""D-42: veto retired; pure weighted composite + separate advisory panel.

Tests the four requirements from the user directive:
  h.1 Advisory fires when any sub-score < 20
  h.2 Advisory does NOT alter the score
  h.3 Advisory JSON persists correctly (as_dict round-trip)
  h.4 Diagnostic-engine agreement path fires when advisory + top-2
      finding point at the same physical cause
"""
import json

from app.tpqi import (
    compute_tpqi, TpqiResult,
    VETO_ADVISORY_THRESHOLD, VETO_ADVISORY_RED_THRESHOLD,
    COPPER_T_K, r_correct_to_ref_temp,
    _build_advisories,
)


class TestAdvisoryFires:
    def test_no_advisory_when_all_high(self):
        r = compute_tpqi(2.0, 2.0, 2.2, 6.3, 0.22)   # everything in-band
        assert r.advisories == []
        assert r.band == "HIGH"

    def test_advisory_when_s_ic_below_threshold(self):
        """Motor 24072026#1 canonical case. D-46 halved tols: what was an
        amber (S_Ic=15.25) is now red (S_Ic=0) since I_ratio 0.889 sits
        outside the tightened 3·tol=0.30 tail."""
        r = compute_tpqi(2.0, 2.0, 5.6, 6.3, 0.22)
        assert len(r.advisories) == 1
        a = r.advisories[0]
        assert a["level"] == "red"                    # D-46 red (was amber)
        assert a["sub_score"] == "S_Ic"
        assert a["value"] < VETO_ADVISORY_RED_THRESHOLD
        # Must name the specific failure modes it catches
        assert "run capacitor" in a["failure_modes"]
        assert "air-gap" in a["failure_modes"]
        # Must give an operator-actionable check
        assert "LCR meter" in a["recommended_check"]
        # Must cite the source
        assert "Fitzgerald" in a["citation"] or "Veinott" in a["citation"]

    def test_red_advisory_when_sub_score_below_5(self):
        """Dead-signal case: R_meas half of R_nominal → R_ratio 0.5.
        D-46 tightened R_ratio_tol to 0.075 → 3·tol=0.225 → 0.5 > 0.225 →
        S_Ra=0 (below the 5 red threshold)."""
        r = compute_tpqi(1.0, 2.0, 2.2, 6.3, 0.22)   # R_meas 1.0 vs R_nominal 2.0
        ra_adv = [a for a in r.advisories if a["sub_score"] == "S_Ra"]
        assert len(ra_adv) == 1
        assert ra_adv[0]["level"] == "red"
        assert ra_adv[0]["value"] < 5.0


class TestAdvisoryDoesNotAlterScore:
    def test_score_pure_weighted_composite_no_veto(self):
        """D-42 core invariant: TPQI = 0.40·S_Ra + 0.30·S_Ic + 0.30·S_PF,
        full stop. Weak sub-score triggers advisory but score unchanged."""
        r = compute_tpqi(2.0, 2.0, 5.6, 6.3, 0.22)
        expected = 0.40 * r.s_ra + 0.30 * r.s_ic + 0.30 * r.s_pf
        assert abs(r.tpqi - expected) < 0.1
        assert r.veto_triggered is False   # D-42: always False

    def test_score_matches_composite_even_with_red_advisory(self):
        r = compute_tpqi(2.0, 2.0, 2.2, 6.3, 0.0)
        expected = 0.40 * r.s_ra + 0.30 * r.s_ic + 0.30 * r.s_pf
        assert abs(r.tpqi - expected) < 0.1

    def test_motor_1_band_trajectory_documented(self):
        """Motor 24072026#1 trajectory:
          - pre-D-42: LOW (S_Ic-veto capped composite at 40)
          - D-42:     HIGH (74.6, pure composite; amber S_Ic advisory)
          - D-46:     MED  (70.0, tighter tol → S_Ic=0; red S_Ic advisory)
        Each step is documented in the matching commit; the classifier
        MODE is "provisional" throughout — final band interpretation
        depends on the eventual fleet-fitted validation."""
        r = compute_tpqi(2.0, 2.0, 5.6, 6.3, 0.22)
        assert r.band == "MED"
        assert r.tpqi == 70.0
        assert any(a["sub_score"] == "S_Ic" and a["level"] == "red"
                    for a in r.advisories)


class TestAdvisoryPersistence:
    def test_json_roundtrip(self):
        r = compute_tpqi(2.0, 2.0, 5.6, 6.3, 0.22)
        payload = r.as_dict()
        text = json.dumps(payload)
        back = json.loads(text)
        assert "advisories" in back
        assert len(back["advisories"]) == 1
        assert back["advisories"][0]["sub_score"] == "S_Ic"
        assert "recommended_check" in back["advisories"][0]
        assert "citation" in back["advisories"][0]


class TestDiagnosticEngineAlignment:
    """D-42 h.4: when the advisory names an issue (e.g. air-gap) AND the
    diagnostic engine's #1 hypothesis is the same physical cause, surface
    both together. Verified via keyword overlap between advisory
    failure_modes and diagnostic hypothesis id/display_name."""

    def test_advisory_and_diag_align_for_air_gap(self):
        from app.diagnostics import (
            DiagnosticPrimitives, score_hypothesis, _FAULT_LIBRARY,
        )
        # S_Ic-weak input + diagnostic primitives consistent with air-gap
        r = compute_tpqi(2.0, 2.0, 5.6, 6.3, 0.22)
        s_ic_adv = next(a for a in r.advisories if a["sub_score"] == "S_Ic")

        prim = DiagnosticPrimitives(
            i_nl_over_i_fl=0.89, vib_ratio=2.0, sound_ratio=3.0,
        )
        air_gap = next(f for f in _FAULT_LIBRARY
                         if f.fault_id == "air_gap_eccentricity")
        h = score_hypothesis(air_gap, prim)
        # Both sources point at air-gap issues → alignment detectable
        # via keyword overlap:
        assert "air-gap" in s_ic_adv["failure_modes"].lower()
        assert "air-gap" in h.display_name.lower() or \
                 "gap" in h.display_name.lower()
        assert h.confidence >= 40.0    # diagnostic finds it


# ── mutmut gap-fill: surviving mutant #2 and #6 ──────────────────────────────
class TestMutmutGapFill:
    def test_red_advisory_threshold_is_exactly_5(self):
        """Kill mutmut #2: VETO_ADVISORY_RED_THRESHOLD 5.0 → 6.0.

        A sub-score of 5.5 must produce a 'red' advisory (level='red')
        because 5.5 > 5.0 = RED threshold.  If the constant were bumped to
        6.0, a 5.5 sub-score would still trigger red — but a sub-score of
        5.1 would not.  Test both boundary values.
        """
        # sub-score = 5.5 → above 5.0 threshold → amber (not red)
        adv = _build_advisories(5.5, 100.0, 100.0)
        assert len(adv) == 1
        assert adv[0]["level"] == "amber"

        # sub-score = 4.9 → below RED threshold (5.0) → red
        adv_red = _build_advisories(4.9, 100.0, 100.0)
        assert len(adv_red) == 1
        assert adv_red[0]["level"] == "red"

    def test_copper_tk_matches_ieee_112(self):
        """Kill mutmut #6: COPPER_T_K 234.5 → 235.5.

        IEEE 112 §5.7.4 specifies T_k = 234.5 °C for copper.
        r_correct_to_ref_temp(R_1, T_1, T_ref) = R_1 · (T_ref + 234.5) / (T_1 + 234.5).
        A 1°C error in T_k changes the correction by ~0.37% for typical
        workshop temperatures — detectable with a tight assertion.
        """
        assert COPPER_T_K == 234.5, (
            f"COPPER_T_K must be 234.5 per IEEE 112 §5.7.4; got {COPPER_T_K}")
        # Cross-check: R at 75°C corrected back to 20°C reference.
        # R_ref = R_hot × (20 + 234.5) / (75 + 234.5) = R_hot × 254.5 / 309.5
        r_hot = 3.09500  # ohm (chosen so exact ratio is clean)
        expected = r_hot * 254.5 / 309.5
        got = r_correct_to_ref_temp(r_hot, t_measured_c=75.0, t_ref_c=20.0)
        assert abs(got - expected) < 1e-9, f"r_correct_to_ref_temp: {got} != {expected}"
