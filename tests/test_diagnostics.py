"""Unit tests for app/diagnostics.py (D-37 rule engine + D-38/D-39 corrections).

Focus: (a) primitives extraction with real motor JSONs; (b) each fault
signature scores as intended on synthetic inputs; (c) coherence gate;
(d) veto exclusions; (e) PI FAILED single-signal dominance;
(f) wire-gauge is never surfaced (D-36); (g) determinism;
(h) D-39: per-zone thermocouple attribution + has_pump veto + operator
    hand-checks (radial/axial play) + PI-healthy vetoes shorted turns.
"""
import json
from pathlib import Path
from types import SimpleNamespace

from app.diagnostics import (
    _FAULT_LIBRARY,
    MIN_POPULATED_CRITICALS_FOR_NEGATIVE,
    DiagnosticPrimitives,
    build_primitives,
    compute_diagnostics,
    compute_diagnostics_from_primitives,
    populated_critical_primitive_count,
    score_hypothesis,
)


def _fake_ctx(**kw):
    """Build a MotorContext-like namespace with the fields diagnostics reads."""
    defaults = dict(
        tpqi=None, pi_result=None, installation_result=None,
        cycling_result=None, pf_steady_state=None, rpm_noload=None,
        hand_spin=None, bearing_sound=None,
        switch_caps_freshly_serviced=None,
        radial_play=None, axial_play=None,
        has_pump=True,   # default True so stuck_switch is NOT auto-vetoed
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def _fake_mf(tmpdir: Path):
    """Fake MotorFolder with `base` pointing at a temp folder."""
    return SimpleNamespace(base=tmpdir)


def _fake_nameplate(run_cap=40.0, measured=40.0, i_rated=10.0, p_rated=1.5):
    return SimpleNamespace(
        run_cap_uf=run_cap, run_cap_uf_measured=measured,
        i_rated_a=i_rated, p_rated_kw=p_rated,
    )


def _find(fault_id):
    return next(s for s in _FAULT_LIBRARY if s.fault_id == fault_id)


# ─────────── Primitive extraction ───────────

class TestPrimitives:
    def test_empty_ctx(self, tmp_path):
        prim = build_primitives(_fake_ctx(), _fake_mf(tmp_path), _fake_nameplate())
        assert prim.i_nl_over_i_fl is None
        assert prim.pf_steady_state is None
        # Operator observations default to "not_checked" (D-37 / D-39)
        assert prim.hand_spin == "not_checked"
        assert prim.bearing_sound == "not_checked"
        assert prim.radial_play == "not_checked"
        assert prim.axial_play == "not_checked"
        # has_pump reads True from _fake_ctx default (motor came with a pump).
        assert prim.has_pump is True

    def test_extracts_from_tpqi(self, tmp_path):
        ctx = _fake_ctx(tpqi=SimpleNamespace(
            inputs={"R_ratio": 1.05, "I_ratio": 0.89, "PF_steady_state": 0.23}
        ))
        prim = build_primitives(ctx, _fake_mf(tmp_path), _fake_nameplate())
        assert prim.r_ratio == 1.05
        assert prim.r_ratio_dev_pct == 5.0
        assert prim.i_nl_over_i_fl == 0.89
        assert prim.pf_steady_state == 0.23

    def test_extracts_per_zone_heating(self, tmp_path):
        """D-39: three per-zone primitives + three localisations."""
        (tmp_path / "heating_operational.json").write_text(json.dumps({
            "dT_t_fan_c": -3.0, "dT_t_shaft_c": -5.0, "dT_t_cable_c": 14.25,
            "slope_t_fan_c_per_min": -0.75, "slope_t_shaft_c_per_min": -1.25,
            "slope_t_cable_c_per_min": 3.56,
        }))
        prim = build_primitives(_fake_ctx(), _fake_mf(tmp_path), _fake_nameplate())
        # Raw zones
        assert prim.dT_t_fan_c == -3.0
        assert prim.dT_t_shaft_c == -5.0
        assert prim.dT_t_cable_c == 14.25
        # T_cable localisation = dT_t3 − mean(dT_t1, dT_t3) = 14.25 − (-4.0) = 18.25
        assert prim.t_cable_localisation_c == 18.25
        # T_fan localisation = -3.0 − mean(-5, 14.25) = -3.0 − 4.625 = -7.625
        assert prim.t_fan_localisation_c == -7.63 or prim.t_fan_localisation_c == -7.62
        # is_noload_only is False because heating_operational is present
        assert prim.is_noload_only is False
        assert prim.heating_slope_max_c_per_min == 3.56

    def test_noload_fallback_when_operational_missing(self, tmp_path):
        """D-39: if only heating_noload.json exists, is_noload_only=True."""
        (tmp_path / "heating_noload.json").write_text(json.dumps({
            "dT_t_fan_c": 8, "dT_t_shaft_c": 10, "dT_t_cable_c": 12,
            "slope_t_fan_c_per_min": 2, "slope_t_shaft_c_per_min": 2.5,
            "slope_t_cable_c_per_min": 3,
        }))
        prim = build_primitives(_fake_ctx(), _fake_mf(tmp_path), _fake_nameplate())
        assert prim.is_noload_only is True
        assert prim.dT_t_cable_c == 12.0

    def test_extracts_installation_and_cycling(self, tmp_path):
        ctx = _fake_ctx(
            installation_result=SimpleNamespace(vib_ratio=1.89, sound_ratio=5.56),
            cycling_result=SimpleNamespace(max_drift_pct=4.4, inrush_drift_pct=0.0),
            pi_result=SimpleNamespace(band="OVER_RANGE"),
        )
        prim = build_primitives(ctx, _fake_mf(tmp_path), _fake_nameplate())
        assert prim.vib_ratio == 1.89
        assert prim.sound_ratio == 5.56
        assert prim.cycling_drift_max_pct == 4.4
        assert prim.pi_band == "OVER_RANGE"

    def test_cap_delta_from_nameplate(self, tmp_path):
        prim = build_primitives(_fake_ctx(), _fake_mf(tmp_path),
                                  _fake_nameplate(run_cap=40, measured=32))
        assert prim.cap_delta_run_pct == -20.0


# ─────────── Per-fault scoring ───────────

class TestFaultScoring:
    def test_worn_bearings_strong_evidence(self):
        # D-39: heat at T_shaft (bearing zone) reinforces the hypothesis.
        prim = DiagnosticPrimitives(
            vib_ratio=1.9, sound_ratio=5.5,
            t_shaft_localisation_c=10.0, dT_t_shaft_c=40.0,
            hand_spin="grinding", bearing_sound="rumble",
        )
        h = score_hypothesis(_find("worn_bearings"), prim)
        assert h.confidence >= 80.0

    def test_worn_bearings_smooth_hand_spin_penalised(self):
        """D-39: two exclusions (smooth + quiet) each subtract 20.
        vib+sound = 90; − 20 (smooth) − 20 (quiet) = 50."""
        prim = DiagnosticPrimitives(
            vib_ratio=1.9, sound_ratio=5.5,
            hand_spin="smooth", bearing_sound="quiet",
        )
        h = score_hypothesis(_find("worn_bearings"), prim)
        assert h.confidence == 50.0

    def test_worn_bearings_vetoed_when_radial_play_no(self):
        """D-39: operator explicitly confirmed no radial play — subtract 20."""
        prim = DiagnosticPrimitives(
            vib_ratio=1.9, sound_ratio=5.5,
            radial_play="no",
        )
        h = score_hypothesis(_find("worn_bearings"), prim)
        # Two STRONG (90), −20 for radial_play=no → 70
        assert h.confidence == 70.0

    def test_worn_bearings_radial_play_yes_confirms(self):
        """D-39: radial_play=yes is a STRONG (weight-3) direct symptom."""
        prim = DiagnosticPrimitives(
            vib_ratio=1.9, sound_ratio=5.5,
            radial_play="yes",
        )
        h = score_hypothesis(_find("worn_bearings"), prim)
        # 90 (vib+sound) + 45 (radial_play=yes, capped at 100) = 100
        assert h.confidence == 100.0

    def test_worn_bearings_ignores_t3(self):
        """D-40: T_cable hot is baseline (junction is winding-cable exit path).
        Elevated T_cable must NOT penalise worn_bearings — it fires on every
        motor and unfairly disadvantages the bearing hypothesis."""
        prim = DiagnosticPrimitives(
            vib_ratio=2.0, sound_ratio=5.0,
            t_cable_localisation_c=17.0,   # heavy T_cable localisation (BASELINE)
        )
        h = score_hypothesis(_find("worn_bearings"), prim)
        # 90 (vib+sound) with no T_cable-based subtraction (D-40) = 90.
        assert h.confidence == 90.0

    def test_worn_bearings_penalised_when_t1_dominates(self):
        """D-40: only T_fan (fan zone) is a valid 'heat elsewhere' exclusion
        for worn_bearings. T_fan hot means cooling issue, not bearings."""
        prim = DiagnosticPrimitives(
            vib_ratio=2.0, sound_ratio=5.0,
            t_fan_localisation_c=10.0,
        )
        h = score_hypothesis(_find("worn_bearings"), prim)
        assert h.confidence == 70.0

    # ─── shorted turns ───

    def test_shorted_turns_strong(self):
        """D-39: uses t_cable_localisation_c (winding-adjacent junction zone)."""
        prim = DiagnosticPrimitives(
            i_nl_over_i_fl=0.85, t_cable_localisation_c=15.0,
            heating_slope_max_c_per_min=3.5, pf_steady_state=0.10,
        )
        h = score_hypothesis(_find("shorted_stator_turns_few"), prim)
        assert h.confidence >= 80.0

    def test_shorted_turns_veto_when_pi_failed(self):
        prim = DiagnosticPrimitives(
            i_nl_over_i_fl=0.85, t_cable_localisation_c=15.0,
            heating_slope_max_c_per_min=3.5, pf_steady_state=0.10,
            pi_band="FAILED",
        )
        h = score_hypothesis(_find("shorted_stator_turns_few"), prim)
        assert h.confidence == 0.0

    def test_shorted_turns_veto_when_pi_over_range(self):
        """D-38: PI = OVER_RANGE vetoes shorted turns per shop disclosure."""
        prim = DiagnosticPrimitives(
            i_nl_over_i_fl=0.85, t_cable_localisation_c=15.0,
            heating_slope_max_c_per_min=3.5, pf_steady_state=0.10,
            pi_band="OVER_RANGE",
        )
        h = score_hypothesis(_find("shorted_stator_turns_few"), prim)
        assert h.confidence == 0.0

    def test_shorted_turns_veto_when_pi_excellent(self):
        """D-39: any PI band certifying insulation health vetoes shorts."""
        prim = DiagnosticPrimitives(
            i_nl_over_i_fl=0.85, t_cable_localisation_c=15.0,
            pi_band="EXCELLENT",
        )
        h = score_hypothesis(_find("shorted_stator_turns_few"), prim)
        assert h.confidence == 0.0

    def test_shorted_turns_veto_when_pi_good(self):
        """D-39: PI = GOOD (IEEE 43 good band) vetoes shorts."""
        prim = DiagnosticPrimitives(
            i_nl_over_i_fl=0.85, t_cable_localisation_c=15.0,
            pi_band="GOOD",
        )
        h = score_hypothesis(_find("shorted_stator_turns_few"), prim)
        assert h.confidence == 0.0

    def test_shorted_turns_veto_when_pi_healthy(self):
        prim = DiagnosticPrimitives(
            i_nl_over_i_fl=0.85, t_cable_localisation_c=15.0,
            pi_band="HEALTHY",
        )
        h = score_hypothesis(_find("shorted_stator_turns_few"), prim)
        assert h.confidence == 0.0

    # ─── stuck switch ───

    def test_stuck_switch_veto_when_psc(self):
        """D-186 (was D-39 has_pump): a PSC motor has no centrifugal switch;
        an uncoupled cap-start motor (has_pump=False) still can stick."""
        prim = DiagnosticPrimitives(
            i_nl_over_i_fl=0.9, heating_slope_max_c_per_min=3.5,
            has_pump=False, has_centrifugal_switch=False,
        )
        assert score_hypothesis(_find("stuck_centrifugal_switch"), prim).confidence == 0.0
        prim.has_centrifugal_switch = True
        assert score_hypothesis(_find("stuck_centrifugal_switch"), prim).confidence > 0.0

    def test_stuck_switch_veto_when_freshly_serviced(self):
        """D-38: freshly-serviced switch cannot be stuck."""
        prim = DiagnosticPrimitives(
            i_nl_over_i_fl=0.9, heating_slope_max_c_per_min=3.5,
            has_pump=True,          # pump present so no-pump veto doesn't fire
            switch_caps_freshly_serviced="yes",
        )
        h = score_hypothesis(_find("stuck_centrifugal_switch"), prim)
        assert h.confidence == 0.0

    def test_stuck_switch_scores_with_pump_and_no_service(self):
        """Baseline: pump present + switch not serviced → hypothesis stands."""
        prim = DiagnosticPrimitives(
            i_nl_over_i_fl=0.9, heating_slope_max_c_per_min=3.5,
            has_pump=True,
            switch_caps_freshly_serviced="no",
        )
        h = score_hypothesis(_find("stuck_centrifugal_switch"), prim)
        assert h.confidence >= 60.0

    # ─── loose terminal ── D-40: fault removed entirely ──

    def test_loose_terminal_not_in_library(self):
        """D-40: no engineer runs a diagnostic test with loose terminal
        cables. Same class as D-36 (wire-gauge) and D-39 (locked_rotor):
        this hypothesis must never surface. T_cable elevation is baseline (T_cable
        sits over the winding cable exit) and cannot be a fault signal."""
        ids = [s.fault_id for s in _FAULT_LIBRARY]
        assert "loose_terminal_junction_box" not in ids

    def test_no_fault_uses_t3_as_symptom(self):
        """D-40: T_cable primitives (t_cable_localisation_c, dT_t_cable_c) are captured for
        audit but MUST NOT drive any fault SYMPTOM. Every fault that used
        them (shorted_turns, stuck_switch, loose_terminal) has been rewritten
        or removed."""
        for sig in _FAULT_LIBRARY:
            for rule in sig.symptoms:
                assert rule.primitive not in ("t_cable_localisation_c", "dT_t_cable_c"), (
                    f"{sig.fault_id} still uses T_cable as a symptom "
                    f"({rule.primitive}) — D-40 violation")

    # ─── cooling deficient ───

    def test_cooling_deficient_scores_on_t1_localisation(self):
        prim = DiagnosticPrimitives(
            t_fan_localisation_c=12.0, dT_t_fan_c=35.0,
            heating_slope_max_c_per_min=3.5,
        )
        h = score_hypothesis(_find("fan_or_cooling_deficient"), prim)
        assert h.confidence >= 60.0

    def test_cooling_deficient_penalised_when_noload_only(self):
        """D-39: elevated slope alone under no-load may be no-load thermal
        behaviour, not fan failure."""
        prim = DiagnosticPrimitives(
            t_fan_localisation_c=12.0, dT_t_fan_c=35.0,
            heating_slope_max_c_per_min=3.5,
            is_noload_only=True,
        )
        h = score_hypothesis(_find("fan_or_cooling_deficient"), prim)
        # Two STRONG + 1 MODERATE = 120 capped to 100; −20 for noload = 80.
        # (Still ranks, just less aggressive than under operational.)
        assert h.confidence == 80.0

    def test_cooling_deficient_penalised_when_current_elevated(self):
        prim = DiagnosticPrimitives(
            t_fan_localisation_c=12.0, dT_t_fan_c=35.0,
            heating_slope_max_c_per_min=3.5,
            i_nl_over_i_fl=0.9,   # electrical fault more likely
        )
        h = score_hypothesis(_find("fan_or_cooling_deficient"), prim)
        # 100 − 20 (I elevated) = 80
        assert h.confidence == 80.0

    # ─── air gap eccentricity ───

    def test_air_gap_confirmed_by_radial_play(self):
        prim = DiagnosticPrimitives(
            vib_ratio=2.5, sound_ratio=4.5, radial_play="yes",
        )
        h = score_hypothesis(_find("air_gap_eccentricity"), prim)
        # STRONG vib + STRONG sound + STRONG radial → 100
        assert h.confidence == 100.0

    def test_air_gap_penalised_when_no_radial_play(self):
        prim = DiagnosticPrimitives(
            vib_ratio=2.5, sound_ratio=4.5, radial_play="no",
        )
        h = score_hypothesis(_find("air_gap_eccentricity"), prim)
        # 90 − 20 (no radial play) = 70
        assert h.confidence == 70.0

    # ─── insulation / voltage / cap drift ───

    def test_insulation_breakdown_dominates(self):
        prim = DiagnosticPrimitives(pi_band="FAILED")
        h = score_hypothesis(_find("insulation_breakdown"), prim)
        assert h.confidence >= 45.0    # 1 STRONG hit = 45; below coherence

    def test_run_capacitor_drift_single_signal(self):
        prim = DiagnosticPrimitives(cap_delta_run_pct=-25.0)
        h = score_hypothesis(_find("run_capacitor_drift"), prim)
        # One STRONG hit (weight 3) = 45 → above coherence min of 1
        assert h.confidence >= 40.0

    def test_voltage_supply_anomaly(self):
        prim = DiagnosticPrimitives(v_mains_mean=260.0)  # above 253V (230+10%)
        h = score_hypothesis(_find("voltage_supply_anomaly"), prim)
        assert h.confidence >= 40.0

    # ─── locked_rotor REMOVED (D-39) ───

    def test_locked_rotor_not_in_library(self):
        """D-39: locked_rotor removed — safety-capped and never applicable
        by the time diagnostics run."""
        ids = [s.fault_id for s in _FAULT_LIBRARY]
        assert "locked_rotor_or_severe_stall" not in ids


# ─────────── Coherence gate ───────────

class TestCoherence:
    def test_worn_bearings_single_symptom_capped(self):
        """Only vib_ratio elevated — worn_bearings needs coherence≥2."""
        prim = DiagnosticPrimitives(vib_ratio=2.0)
        h = score_hypothesis(_find("worn_bearings"), prim)
        assert h.confidence <= 40.0

    def test_air_gap_two_symptoms_ok(self):
        prim = DiagnosticPrimitives(vib_ratio=2.0, sound_ratio=3.0)
        h = score_hypothesis(_find("air_gap_eccentricity"), prim)
        assert h.confidence > 40.0    # coherence met (2 symptoms), not clamped


# ─────────── PI FAILED dominates ───────────

class TestPiFailed:
    def test_pi_failed_dominates(self, tmp_path):
        ctx = _fake_ctx(pi_result=SimpleNamespace(band="FAILED"))
        result = compute_diagnostics(ctx, _fake_mf(tmp_path), _fake_nameplate())
        assert len(result.ranked) >= 1
        assert result.ranked[0].fault_id == "insulation_breakdown"
        assert result.ranked[0].confidence >= 40.0


# ─────────── Wire-gauge NEVER surfaces (D-36) ───────────

class TestWireGaugeNeverSurfaces:
    def test_wire_gauge_absent_from_all_verdicts(self, tmp_path):
        ctx = _fake_ctx(
            tpqi=SimpleNamespace(inputs={
                "R_ratio": 1.5, "I_ratio": 0.9, "PF_steady_state": 0.05,
            }, as_dict=lambda: {}),
            installation_result=SimpleNamespace(vib_ratio=3.0, sound_ratio=6.0),
            cycling_result=SimpleNamespace(max_drift_pct=20.0, inrush_drift_pct=15.0),
            pi_result=SimpleNamespace(band="QUESTIONABLE"),
        )
        (tmp_path / "heating_operational.json").write_text(json.dumps({
            "dT_t_fan_c": 5, "dT_t_shaft_c": 6, "dT_t_cable_c": 20,
            "slope_t_fan_c_per_min": 1, "slope_t_shaft_c_per_min": 1.2, "slope_t_cable_c_per_min": 5,
        }))
        result = compute_diagnostics(ctx, _fake_mf(tmp_path), _fake_nameplate())
        text = json.dumps(result.as_dict()).lower()
        assert "wire gauge" not in text
        assert "undersized wire" not in text
        assert "undersized rewind" not in text


# ─────────── Determinism ───────────

class TestDeterminism:
    def test_same_input_same_ranking(self, tmp_path):
        ctx = _fake_ctx(
            tpqi=SimpleNamespace(inputs={
                "R_ratio": 1.0, "I_ratio": 0.89, "PF_steady_state": 0.23,
            }, as_dict=lambda: {}),
            installation_result=SimpleNamespace(vib_ratio=1.9, sound_ratio=5.5),
            hand_spin="grinding", bearing_sound="rumble",
        )
        r1 = compute_diagnostics(ctx, _fake_mf(tmp_path), _fake_nameplate())
        r2 = compute_diagnostics(ctx, _fake_mf(tmp_path), _fake_nameplate())
        ids1 = [(h.fault_id, h.confidence) for h in r1.ranked]
        ids2 = [(h.fault_id, h.confidence) for h in r2.ranked]
        assert ids1 == ids2

    def test_empty_input_returns_empty_ranking(self, tmp_path):
        # PART L (D-97) guard: with EMPTY primitives (< 4 of 7 critical
        # populated), the negative verdict is refused in favour of
        # INSUFFICIENT_DATA — not a "no fault detected" claim.
        result = compute_diagnostics(_fake_ctx(), _fake_mf(tmp_path),
                                       _fake_nameplate())
        assert result.ranked == []
        assert "INSUFFICIENT_DATA" in result.plain_text


# ─────────── PART L (D-97): populated-primitive false-negative guard
class TestPartLGuard:
    def test_populated_critical_count_zero_on_empty(self):
        n, missing = populated_critical_primitive_count(DiagnosticPrimitives())
        assert n == 0
        assert len(missing) >= MIN_POPULATED_CRITICALS_FOR_NEGATIVE

    def test_populated_critical_count_ignores_not_checked_for_hand_spin(self):
        p = DiagnosticPrimitives(hand_spin="not_checked")
        n, _ = populated_critical_primitive_count(p)
        assert n == 0

    def test_populated_critical_count_counts_answered_unknown(self):
        p = DiagnosticPrimitives(hand_spin="smooth")
        n, _ = populated_critical_primitive_count(p)
        assert n == 1

    def test_below_threshold_returns_insufficient_data(self):
        # Populate ONLY R_ratio (healthy) so no rule matches; only 1 of
        # 7 critical primitives populated → L guard fires.
        p = DiagnosticPrimitives(r_ratio=1.02)
        result = compute_diagnostics_from_primitives(p)
        assert "INSUFFICIENT_DATA" in result.plain_text
        assert "1 of 7" in result.plain_text

    def test_at_threshold_emits_normal_negative_verdict(self):
        # Populate all critical primitives with healthy values (no fault
        # signature matches at those values) → negative verdict defensible.
        p = DiagnosticPrimitives(
            r_ratio=1.02, i_nl_over_i_fl=0.65, pf_steady_state=0.22,
            dT_t_shaft_c=45.0, pi_band="GOOD",
            vib_broadband_rms_g=0.15, hand_spin="smooth",
        )
        result = compute_diagnostics_from_primitives(p)
        assert "INSUFFICIENT_DATA" not in result.plain_text


# ─────────── Disk shape ───────────

class TestDiskShape:
    def test_as_dict_is_json_serialisable(self, tmp_path):
        ctx = _fake_ctx(
            installation_result=SimpleNamespace(vib_ratio=2.0, sound_ratio=4.0),
        )
        result = compute_diagnostics(ctx, _fake_mf(tmp_path), _fake_nameplate())
        payload = result.as_dict()
        text = json.dumps(payload)
        back = json.loads(text)
        assert "ranked" in back
        assert "primitives" in back
        assert "plain_text" in back
        assert "note" in back
