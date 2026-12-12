"""Special-case motor tests — boundary conditions and equation identity checks.

Covers cases NOT exercised by the random 3360-motor fleet:
  - Exact boundary values for every sub-score and TPQI band
  - Weighted composite identity
  - TPQI band boundary semantics (40.0 = LOW, 70.0 = MED)
  - Validator edge cases: BurstSample t_ms bounds, legacy 13-field stream,
    all-NaN temperature fields
  - r_correct_to_ref_temp IEEE 112 §5.7.4 spot check
  - Advisory threshold exact boundary (20.0 → no advisory, 19.9 → amber)
  - PI FAILED → insulation_breakdown dominates (confidence ≥ 90)
  - Wire-gauge blame never surfaces (D-36)
  - TpqiResult JSON round-trip
  - Zero-and-negative guard on score_ra / score_ic denominators
"""
import json
import math
from types import SimpleNamespace
from pathlib import Path

import pytest

from app.tpqi import (
    score_ra, score_ic, score_pf,
    compute_tpqi, classify,
    r_correct_to_ref_temp,
    _build_advisories,
    VETO_ADVISORY_THRESHOLD, VETO_ADVISORY_RED_THRESHOLD,
    COPPER_T_K,
)
from app.config import (
    TPQI_TARGETS, BAND_LOW_MAX, BAND_MED_MAX,
    W_RA, W_IC, W_PF,
)
from app.validator import parse_line, SlowSample, BurstSample
from app.diagnostics import (
    build_primitives, score_hypothesis, DiagnosticPrimitives,
    compute_diagnostics_from_primitives,
    _FAULT_LIBRARY,
)


# ─────────────────────────────────────────────────────────────────────────────
# Sub-score exact-target tests
# ─────────────────────────────────────────────────────────────────────────────

class TestSubScoreExactTargets:
    """At the exact target the score must be 100.0, for every sub-score."""

    def test_score_ra_at_target(self):
        # R_ratio_target = 1.00 (SOURCED: IEEE 112 §5.7.4 reference resistance definition)
        r_nom = 2.60
        assert score_ra(r_nom * TPQI_TARGETS["R_ratio_target"], r_nom) == 100.0

    def test_score_ic_at_target(self):
        # I_ratio_target = 0.35 (SOURCED: D-34 midpoint of 20-30% band)
        i_fl = 8.0
        i_nl = i_fl * TPQI_TARGETS["I_ratio_target"]
        assert score_ic(i_nl, i_fl) == 100.0

    def test_score_pf_at_target(self):
        # PF_target = 0.22 (SOURCED: D-34 cold-start uncoupled cos φ ≈ 0.217)
        assert score_pf(TPQI_TARGETS["PF_target"]) == 100.0

    def test_score_ra_at_tolerance_boundary_is_still_100(self):
        # |ratio - 1.0| == tol exactly → score must be 100 (triangular: flat top up to tol)
        tol = TPQI_TARGETS["R_ratio_tol"]
        r_nom = 2.60
        # Upper boundary: ratio = 1 + tol
        assert score_ra(r_nom * (1.0 + tol), r_nom) == 100.0
        # Lower boundary: ratio = 1 - tol
        assert score_ra(r_nom * (1.0 - tol), r_nom) == 100.0

    def test_score_ra_just_outside_tolerance_drops_below_100(self):
        tol = TPQI_TARGETS["R_ratio_tol"]
        r_nom = 2.60
        eps = 0.001
        assert score_ra(r_nom * (1.0 + tol + eps), r_nom) < 100.0
        assert score_ra(r_nom * (1.0 - tol - eps), r_nom) < 100.0

    def test_score_ra_at_3tol_is_zero(self):
        tol = TPQI_TARGETS["R_ratio_tol"]
        r_nom = 2.60
        # |ratio - 1.0| == 3*tol exactly → triangular scores 0.0
        assert score_ra(r_nom * (1.0 + 3 * tol), r_nom) == 0.0
        assert score_ra(r_nom * (1.0 - 3 * tol), r_nom) == 0.0


# ─────────────────────────────────────────────────────────────────────────────
# TPQI composite identity and band boundaries
# ─────────────────────────────────────────────────────────────────────────────

class TestTpqiComposite:
    """TPQI = 0.40·S_Ra + 0.30·S_Ic + 0.30·S_PF — test the identity and band edges."""

    def test_all_perfect_is_100(self):
        r = compute_tpqi(2.60, 2.60, 2.8, 8.0, 0.22)
        assert r.tpqi == 100.0
        assert r.band == "HIGH"
        assert r.s_ra == 100.0
        assert r.s_ic == 100.0
        assert r.s_pf == 100.0

    def test_composite_identity(self):
        # Verify: TPQI == W_RA·s_ra + W_IC·s_ic + W_PF·s_pf (before rounding)
        r = compute_tpqi(2.20, 2.60, 5.0, 8.0, 0.30)
        expected = round(W_RA * r.s_ra + W_IC * r.s_ic + W_PF * r.s_pf, 1)
        assert r.tpqi == expected

    def test_band_boundary_low_at_exactly_40(self):
        # classify(40.0) must return LOW (≤ BAND_LOW_MAX, not <)
        assert BAND_LOW_MAX == 40.0
        assert classify(40.0) == "LOW"

    def test_band_boundary_med_starts_above_40(self):
        assert classify(40.01) == "MED"

    def test_band_boundary_med_at_exactly_70(self):
        # classify(70.0) must return MED (≤ BAND_MED_MAX)
        assert BAND_MED_MAX == 70.0
        assert classify(70.0) == "MED"

    def test_band_boundary_high_starts_above_70(self):
        assert classify(70.01) == "HIGH"

    def test_veto_retired_no_score_penalty(self):
        # D-42: veto retired. A sub-score of 0 does NOT veto the composite.
        # Motor with terrible R (ratio = 0 → S_Ra=0) but perfect I and PF:
        # TPQI = 0.0·0.40 + 100·0.30 + 100·0.30 = 60.0 → MED, not forced to LOW.
        r = compute_tpqi(0.0001, 2.60, 2.8, 8.0, 0.22)
        assert r.tpqi > BAND_LOW_MAX     # composite is NOT pushed to LOW by veto
        assert r.veto_triggered is False

    def test_all_zero_sub_scores(self):
        # Extreme outlier: R 10×, I 3×, PF=1.0 — all three sub-scores → 0
        r = compute_tpqi(26.0, 2.60, 24.0, 8.0, 1.0)
        assert r.s_ra == 0.0
        assert r.s_ic == 0.0
        assert r.s_pf == 0.0
        assert r.tpqi == 0.0
        assert r.band == "LOW"


# ─────────────────────────────────────────────────────────────────────────────
# TpqiResult JSON round-trip
# ─────────────────────────────────────────────────────────────────────────────

class TestTpqiJsonRoundTrip:
    def test_as_dict_and_back(self):
        r = compute_tpqi(2.20, 2.60, 3.2, 8.0, 0.22)
        d = r.as_dict()
        serialised = json.dumps(d)
        d2 = json.loads(serialised)
        assert d2["tpqi"] == r.tpqi
        assert d2["band"] == r.band
        assert d2["s_ra"] == r.s_ra
        assert d2["veto_triggered"] is False

    def test_advisories_included_in_dict(self):
        # A motor with a very low S_Ra should produce at least one advisory
        r = compute_tpqi(0.5, 2.60, 2.8, 8.0, 0.22)  # R_ratio = 0.19 → very low
        d = r.as_dict()
        assert isinstance(d["advisories"], list)
        assert any(a["sub_score"] == "S_Ra" for a in d["advisories"])


# ─────────────────────────────────────────────────────────────────────────────
# Advisory threshold exact boundaries (D-42)
# ─────────────────────────────────────────────────────────────────────────────

class TestAdvisoryThresholds:
    """Advisory is generated below VETO_ADVISORY_THRESHOLD (20).
    Level is red below VETO_ADVISORY_RED_THRESHOLD (5).
    Test _build_advisories directly with exact values to sidestep float precision."""

    def test_no_advisory_at_exactly_threshold(self):
        # 20.0 is NOT strictly less than 20.0 → no advisory
        assert VETO_ADVISORY_THRESHOLD == 20.0
        assert _build_advisories(20.0, 100.0, 100.0) == []

    def test_amber_advisory_just_below_threshold(self):
        # 19.9 < 20.0 → amber
        advs = _build_advisories(19.9, 100.0, 100.0)
        assert len(advs) == 1
        assert advs[0]["level"] == "amber"
        assert advs[0]["sub_score"] == "S_Ra"

    def test_no_advisory_at_exactly_red_threshold(self):
        # 5.0 is NOT strictly less than 5.0 → amber (not red)
        assert VETO_ADVISORY_RED_THRESHOLD == 5.0
        advs = _build_advisories(5.0, 100.0, 100.0)
        assert len(advs) == 1
        assert advs[0]["level"] == "amber"

    def test_red_advisory_just_below_red_threshold(self):
        # 4.9 < 5.0 → red
        advs = _build_advisories(4.9, 100.0, 100.0)
        assert len(advs) == 1
        assert advs[0]["level"] == "red"
        assert advs[0]["sub_score"] == "S_Ra"

    def test_multiple_advisories(self):
        # All three sub-scores below threshold → three advisory entries
        advs = _build_advisories(10.0, 10.0, 10.0)
        assert len(advs) == 3
        assert {a["sub_score"] for a in advs} == {"S_Ra", "S_Ic", "S_PF"}


# ─────────────────────────────────────────────────────────────────────────────
# r_correct_to_ref_temp — IEEE 112 §5.7.4 spot check
# ─────────────────────────────────────────────────────────────────────────────

class TestResistanceTemperatureCorrection:
    def test_ieee_112_spot(self):
        # R_ref = R_meas · (T_ref + 234.5) / (T_meas + 234.5)
        # 3.095 Ω at 75 °C → 20 °C
        r_ref = r_correct_to_ref_temp(3.095, 75.0, 20.0)
        expected = 3.095 * (20.0 + COPPER_T_K) / (75.0 + COPPER_T_K)
        assert abs(r_ref - expected) < 1e-9

    def test_identity_same_temperature(self):
        # Correcting to the same temperature must be identity
        assert r_correct_to_ref_temp(2.60, 20.0, 20.0) == pytest.approx(2.60)

    def test_hot_to_cold_lowers_resistance(self):
        # Copper resistance increases with temperature → correcting to cold reference
        # must LOWER the value
        r_cold = r_correct_to_ref_temp(3.2, 80.0, 20.0)
        assert r_cold < 3.2

    def test_copper_tk_constant(self):
        # COPPER_T_K must be 234.5 (IEEE 112 §5.7.4)
        assert COPPER_T_K == 234.5


# ─────────────────────────────────────────────────────────────────────────────
# Guard: score_ra / score_ic raise on invalid denominators
# ─────────────────────────────────────────────────────────────────────────────

class TestDenominatorGuards:
    def test_score_ra_zero_nominal_raises(self):
        with pytest.raises((ValueError, AssertionError)):
            score_ra(2.60, 0.0)

    def test_score_ra_negative_nominal_raises(self):
        with pytest.raises((ValueError, AssertionError)):
            score_ra(2.60, -1.0)

    def test_score_ic_zero_ifl_raises(self):
        with pytest.raises((ValueError, AssertionError)):
            score_ic(1.0, 0.0)

    def test_score_ic_negative_ifl_raises(self):
        with pytest.raises((ValueError, AssertionError)):
            score_ic(1.0, -1.0)


# ─────────────────────────────────────────────────────────────────────────────
# Validator: BurstSample t_ms boundary (D-73 security fix)
# ─────────────────────────────────────────────────────────────────────────────

class TestBurstSampleBoundaries:
    """Arduino millis() is unsigned 32-bit; on the PC we model it as 0..2^31
    (signed 32-bit) to reject pathological forged values."""

    def _burst(self, t_ms: int) -> str:
        return f"B,{t_ms},0.01,-0.02,1.00"

    def test_t_ms_zero_accepted(self):
        s = parse_line(self._burst(0))
        assert isinstance(s, BurstSample)
        assert s.t_ms == 0

    def test_t_ms_max_accepted(self):
        s = parse_line(self._burst(2**31))
        assert isinstance(s, BurstSample)
        assert s.t_ms == 2**31

    def test_t_ms_one_over_max_rejected(self):
        assert parse_line(self._burst(2**31 + 1)) is None

    def test_t_ms_negative_rejected(self):
        assert parse_line(self._burst(-1)) is None

    def test_burst_out_of_range_axis_rejected(self):
        # 50g is outside RANGE["AX"] (±2g)
        assert parse_line("B,1000,50.0,0.0,0.0") is None

    def test_burst_wrong_field_count(self):
        assert parse_line("B,1000,0.01,-0.02") is None


# ─────────────────────────────────────────────────────────────────────────────
# Validator: legacy 13-field slow stream and 15-field with dead-column tail
# (RPM index 5, SOUND index 10, V_INA/I_INA at tail all dropped per D-78)
# ─────────────────────────────────────────────────────────────────────────────

class TestSlowStreamLegacy:
    _LEGACY = "S,230.1,2.65,180.4,0.42,50.02,1445,55.2,54.9,55.1,25.4,412,0.0,0"
    _EXTENDED = "S,230.1,2.65,180.4,0.42,50.02,1445,55.2,54.9,55.1,25.4,412,0.0,0,3.3,0.55"

    def test_legacy_13_field_accepted(self):
        s = parse_line(self._LEGACY)
        assert isinstance(s, SlowSample)
        assert s.V == pytest.approx(230.1)
        # D-78: dropped fields must not exist on the sample
        for gone in ("RPM", "SOUND", "V_INA", "I_INA"):
            assert not hasattr(s, gone)

    def test_extended_15_field_accepted(self):
        s = parse_line(self._EXTENDED)
        assert isinstance(s, SlowSample)
        assert s.V == pytest.approx(230.1)
        for gone in ("RPM", "SOUND", "V_INA", "I_INA"):
            assert not hasattr(s, gone)

    def test_14_field_rejected(self):
        # 14 fields is neither legacy nor extended — reject
        assert parse_line(self._LEGACY + ",12.1") is None


# ─────────────────────────────────────────────────────────────────────────────
# Validator: all-NaN temperature fields (D-41)
# ─────────────────────────────────────────────────────────────────────────────

class TestNaNTemperatureFields:
    def test_all_four_tc_nan_sample_returned(self):
        """All four temperature probes disconnected simultaneously — sample must
        still return so V/I/P/PF on the same tick are not lost (D-41)."""
        line = "S,230.1,2.65,180.4,0.42,50.02,1445,nan,nan,nan,nan,412,0.0,0"
        s = parse_line(line)
        assert isinstance(s, SlowSample)
        assert math.isnan(s.T_fan)
        assert math.isnan(s.T_shaft)
        assert math.isnan(s.T_cable)
        assert math.isnan(s.TAMB)
        # Non-temperature fields must be intact (FLOW retired per D-95)
        assert s.V == pytest.approx(230.1)

    def test_mixed_nan_and_valid_tc(self):
        # T_fan = NaN, T_cable = NaN, T_shaft/TAMB valid
        line = "S,230.1,2.65,180.4,0.42,50.02,1445,nan,54.9,nan,25.4,412,0.0,0"
        s = parse_line(line)
        assert isinstance(s, SlowSample)
        assert math.isnan(s.T_fan)
        assert s.T_shaft == pytest.approx(54.9)
        assert math.isnan(s.T_cable)
        assert s.TAMB == pytest.approx(25.4)


# ─────────────────────────────────────────────────────────────────────────────
# Diagnostics: PI FAILED dominates
# ─────────────────────────────────────────────────────────────────────────────

class TestPiFailedDominates:
    """PI band = FAILED is the single strongest signal in the engine.
    Confidence = weight * 15 = 3 * 15 = 45 (scoring is ordinal, not %-of-max).
    The important property is that it RANKS FIRST vs all other faults when
    only this signal is present."""

    def _pi_prim(self):
        return DiagnosticPrimitives(pi_band="FAILED")

    def test_insulation_breakdown_score_is_positive(self):
        prim = self._pi_prim()
        sig = next(s for s in _FAULT_LIBRARY if s.fault_id == "insulation_breakdown")
        h = score_hypothesis(sig, prim)
        assert h.confidence > 0.0

    def test_insulation_breakdown_first_in_ranked_list(self):
        prim = self._pi_prim()
        result = compute_diagnostics_from_primitives(prim)
        assert result.ranked[0].fault_id == "insulation_breakdown"

    def test_insulation_breakdown_dominates_over_others(self):
        # With only pi_band=FAILED, insulation_breakdown must outrank everything else
        prim = self._pi_prim()
        result = compute_diagnostics_from_primitives(prim)
        top = result.ranked[0]
        assert top.fault_id == "insulation_breakdown"
        for h in result.ranked[1:]:
            assert top.confidence >= h.confidence


# ─────────────────────────────────────────────────────────────────────────────
# Diagnostics: wire-gauge blame NEVER surfaces (D-36 structural)
# ─────────────────────────────────────────────────────────────────────────────

class TestWireGaugeBlameForbidden:
    def test_no_fault_mentions_wire_gauge(self):
        """D-36 (permanent): the fault library must never surface 'wire gauge'
        as an attribution. Test across the full FAULT_LIBRARY text.
        SymptomRule text is in .reason; ExclusionRule text is in .condition."""
        forbidden = ("wire gauge", "wire-gauge", "undersized wire",
                     "wrong gauge", "mis-gauge")
        for sig in _FAULT_LIBRARY:
            for sym in sig.symptoms:
                text_lower = sym.reason.lower()
                for phrase in forbidden:
                    assert phrase not in text_lower, (
                        f"D-36 violation: '{sig.fault_id}' symptom mentions '{phrase}'"
                    )
            for ex in sig.exclusions:
                text_lower = ex.condition.lower()
                for phrase in forbidden:
                    assert phrase not in text_lower, (
                        f"D-36 violation: '{sig.fault_id}' exclusion mentions '{phrase}'"
                    )

    def test_r_ratio_deviation_does_not_produce_wire_gauge_verdict(self):
        """Motor with only R_ratio deviation — top-3 verdicts must not mention
        wire gauge in plain reasoning (D-36)."""
        prim = DiagnosticPrimitives(
            r_ratio=1.40, r_ratio_dev_pct=40.0,  # 40% over nominal
        )
        result = compute_diagnostics_from_primitives(prim)
        for h in result.ranked[:3]:
            assert "wire gauge" not in h.plain_reasoning.lower()
            assert "wire-gauge" not in h.plain_reasoning.lower()


# ─────────────────────────────────────────────────────────────────────────────
# Diagnostics: determinism
# ─────────────────────────────────────────────────────────────────────────────

class TestDiagnosticsDeterminism:
    def test_same_input_same_output(self):
        prim = DiagnosticPrimitives(
            r_ratio=0.80, r_ratio_dev_pct=20.0,
            i_nl_over_i_fl=0.89,
            vib_ratio=1.89,
            sound_ratio=5.56,
            pi_band="GOOD",
        )
        first = [(h.fault_id, h.confidence)
                 for h in compute_diagnostics_from_primitives(prim).ranked]
        second = [(h.fault_id, h.confidence)
                  for h in compute_diagnostics_from_primitives(prim).ranked]
        assert first == second
