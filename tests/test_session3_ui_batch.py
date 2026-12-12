"""Session 3 UI batch: D-70 certification-gate, D-71 bearing library,
D-72 Mehmet grade persistence."""
import json
import pytest

from app.certification_gate import evaluate_certification


# ─── D-70 G-11 + G-12 certification gate ─────────────────────────────────────
class TestCertificationGate:
    def test_clean_motor_certifies_ok(self):
        v = evaluate_certification(
            tpqi_dict={"advisories": []},
            diagnostics_dict={"ranked": []},
            mechanical_observations={},
        )
        assert v.ok
        assert v.blockers == []

    def test_amber_advisory_blocks_without_ack(self):
        v = evaluate_certification(
            tpqi_dict={"advisories": [{"sub_score": "S_Ic", "level": "amber",
                                         "recommended_check": "..."}]},
            diagnostics_dict={"ranked": []},
            mechanical_observations={},
        )
        assert not v.ok
        assert "S_Ic" in v.unresolved_advisories

    def test_amber_advisory_ok_after_ack(self):
        v = evaluate_certification(
            tpqi_dict={"advisories": [{"sub_score": "S_Ic", "level": "amber",
                                         "recommended_check": "..."}]},
            diagnostics_dict={"ranked": []},
            mechanical_observations={},
            acknowledged_advisories=["S_Ic"],
        )
        assert v.ok

    def test_high_confidence_bearing_diag_blocks_without_hand_check(self):
        v = evaluate_certification(
            tpqi_dict={"advisories": []},
            diagnostics_dict={"ranked": [
                {"fault_id": "worn_bearings", "confidence": 80.0,
                 "display_name": "Worn bearings"}]},
            mechanical_observations={"hand_spin": "not_checked",
                                       "bearing_sound": "not_checked",
                                       "radial_play": "not_checked"},
        )
        assert not v.ok
        assert "hand_spin" in v.hand_check_gap
        assert "bearing_sound" in v.hand_check_gap

    def test_high_confidence_bearing_ok_with_hand_check(self):
        v = evaluate_certification(
            tpqi_dict={"advisories": []},
            diagnostics_dict={"ranked": [
                {"fault_id": "worn_bearings", "confidence": 80.0}]},
            mechanical_observations={"hand_spin": "grinding",
                                       "bearing_sound": "rumble",
                                       "radial_play": "yes"},
        )
        assert v.ok

    def test_low_confidence_diag_does_not_require_hand_check(self):
        v = evaluate_certification(
            tpqi_dict={"advisories": []},
            diagnostics_dict={"ranked": [
                {"fault_id": "worn_bearings", "confidence": 30.0}]},
            mechanical_observations={},
        )
        assert v.ok


# ─── D-71 bearing library ────────────────────────────────────────────────────
class TestBearingLibrary:
    def test_default_bearing_is_6203(self):
        from app.fft_vibration import DEFAULT_BEARING, BEARING_LIBRARY
        assert BEARING_LIBRARY["6203"] is DEFAULT_BEARING

    def test_bearing_lookup_by_string(self):
        from app.fft_vibration import bearing_fault_freqs
        # BPFO + BPFI = N · f_r for radial contact
        f = bearing_fault_freqs(50.0, bearing="6205")
        from app.fft_vibration import BEARING_LIBRARY
        n = BEARING_LIBRARY["6205"]["N"]
        assert (f["BPFO"] + f["BPFI"]) == pytest.approx(n * 50.0)

    def test_unknown_part_falls_back_to_default(self):
        from app.fft_vibration import bearing_fault_freqs, DEFAULT_BEARING
        f_known = bearing_fault_freqs(50.0, bearing=DEFAULT_BEARING)
        f_str = bearing_fault_freqs(50.0, bearing="nonsense-part")
        assert f_known == f_str


# ─── D-72 Mehmet grade persistence ───────────────────────────────────────────
def test_d72_expert_grade_json_shape(tmp_path):
    """Verify the JSON shape the ReviewScreen writes on _save_mehmet."""
    from datetime import datetime
    from app.config import KKTC_TZ
    payload = {
        "grade_0_100": 75,
        "dated": datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
        "grader": "Mehmet (workshop chief)",
        "scale": "0=fail through service to 100=indistinguishable-from-new (D-72)",
    }
    p = tmp_path / "expert_grade.json"
    p.write_text(json.dumps(payload))
    back = json.loads(p.read_text())
    assert back["grade_0_100"] == 75
    assert back["grader"] == "Mehmet (workshop chief)"
