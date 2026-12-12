"""TPQI unit tests. Run: pytest -q tests/"""
import pytest
from app.tpqi import (
    score_ra, score_ic, score_pf,
    compute_tpqi, classify,
    r_nominal_from_caliper, r_nominal_empirical,
)


class TestSubScores:
    def test_ra_perfect(self):
        # R_meas exactly matches nominal → 100
        assert score_ra(10.0, 10.0) == 100.0

    def test_ra_within_tol(self):
        # D-46 (tol halved 0.15 → 0.075): within ±7.5 % → still 100
        assert score_ra(10.05, 10.0) == 100.0
        assert score_ra(9.3, 10.0)   == 100.0

    def test_ra_far(self):
        # 60 % low → 0 (|Δ|=0.6 >> 3·tol=0.225)
        assert score_ra(4.0, 10.0) == 0.0

    def test_ic_perfect(self):
        assert score_ic(2.8, 8.0) == 100.0     # ratio 0.35 exact

    def test_pf_perfect(self):
        # D-34: PF target now = 0.22 (published no-load PF ≈ 0.217) since
        # the cold-start test is UNCOUPLED (motor not loaded). Was 0.72
        # previously (which is the LOADED PF, not applicable here).
        assert score_pf(0.22) == 100.0

    def test_pf_loaded_range_now_scores_zero(self):
        # 0.72 was the OLD target — for a LOADED motor. For our uncoupled
        # cold-start test that's way outside healthy no-load PF range.
        assert score_pf(0.72) == 0.0

    def test_pf_low(self):
        # Very high value (loaded PF full torque) → far outside no-load band
        assert score_pf(0.90) == 0.0


class TestClassify:
    def test_bands(self):
        assert classify(0.0)  == "LOW"
        assert classify(40.0) == "LOW"
        assert classify(41.0) == "MED"
        assert classify(70.0) == "MED"
        assert classify(70.1) == "HIGH"
        assert classify(100.0) == "HIGH"


class TestComposite:
    def test_perfect_motor(self):
        # D-34: PF target updated to 0.22 (no-load PF, uncoupled test)
        r = compute_tpqi(r_meas_ohm=10, r_nominal_ohm=10,
                         i_nl_a=2.8, i_fl_a=8.0,
                         pf_steady_state=0.22)
        assert r.tpqi == 100.0
        assert r.band == "HIGH"
        assert not r.veto_triggered

    def test_veto_retired_low_sub_score_yields_advisory_not_veto(self):
        """D-42: hard veto discarded. Weak sub-score no longer caps the
        composite to 40. D-46 (tol halved): the same input now scores 0
        instead of 12.5 for S_Ic — narrower tail, faster decay to 0."""
        # I_ratio 0.9 → |0.9-0.35|=0.55; D-46 tol=0.10 → 3·tol=0.30 → S_Ic=0
        # Composite = 0.4·100 + 0.3·0 + 0.3·100 = 70 (MED boundary)
        r = compute_tpqi(r_meas_ohm=10, r_nominal_ohm=10,
                         i_nl_a=7.2, i_fl_a=8.0,
                         pf_steady_state=0.22)
        assert r.veto_triggered is False    # D-42: always False
        assert r.s_ic == 0.0
        assert r.tpqi == 70.0
        assert r.band == "MED"
        # A red advisory MUST fire (S_Ic=0 < 5 red threshold, D-46 tightening
        # pushes what was amber under Session-1 tols into red under Session-2)
        s_ic_adv = [a for a in r.advisories if a["sub_score"] == "S_Ic"]
        assert len(s_ic_adv) == 1
        assert s_ic_adv[0]["level"] == "red"
        assert "run capacitor" in s_ic_adv[0]["failure_modes"]

    def test_medium_motor(self):
        # Land squarely in MED (41..70). D-46 halved tols; new maths:
        #   R  ratio 1.10, target 1.00, tol 0.075 → |Δ|=0.10, 3·tol=0.225
        #                 → 100·(1-(0.10-0.075)/0.15) = 83.33 → 0.4·83.33 = 33.33
        #   I  ratio 0.40, target 0.35, tol 0.10 → within tol → 100 → 0.3·100 = 30
        #   PF        0.22, target 0.22, tol 0.05 → within tol → 100 → 0.3·100 = 30
        #   TPQI = 33.33 + 30 + 30 = 93.33 → HIGH. Push R further to reach MED.
        #   R ratio 1.20: |Δ|=0.20, 100·(1-(0.20-0.075)/0.15) = 16.67 → 0.4·16.67 = 6.67
        #   TPQI = 6.67 + 30 + 30 = 66.67 → MED
        r = compute_tpqi(r_meas_ohm=12.0, r_nominal_ohm=10.0,
                         i_nl_a=3.2, i_fl_a=8.0,
                         pf_steady_state=0.22)
        assert 41 <= r.tpqi <= 70, f"got {r.tpqi}"
        assert r.band == "MED"


class TestRNominal:
    def test_caliper_1mm_50turns_10cm(self):
        r = r_nominal_from_caliper(wire_diameter_mm=1.0,
                                    mean_turn_length_m=0.10,
                                    n_turns_est=50)
        # Ballpark: L=5m, R = 4·1.72e-8·5 / π·(1e-3)² ≈ 0.11 Ω
        assert 0.05 < r < 0.20

    def test_empirical_scales_with_power(self):
        r_small = r_nominal_empirical(0.5)     # small motor → higher R
        r_big   = r_nominal_empirical(1.5)     # bigger → lower R
        assert r_small > r_big
