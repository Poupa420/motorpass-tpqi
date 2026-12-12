import pytest

from app.pi_test import classify_pi, compute_pi, recommend_pi


class TestClassify:
    def test_bands(self):
        assert classify_pi(0.5) == "DANGEROUS"
        assert classify_pi(0.99) == "DANGEROUS"
        assert classify_pi(1.0)  == "QUESTIONABLE"
        assert classify_pi(1.99) == "QUESTIONABLE"
        assert classify_pi(2.0)  == "GOOD"
        assert classify_pi(3.99) == "GOOD"
        assert classify_pi(4.0)  == "EXCELLENT"
        assert classify_pi(10.0) == "EXCELLENT"


class TestCompute:
    def test_good_insulation(self):
        r = compute_pi(r_1min_mohm=100.0, r_10min_mohm=300.0)
        assert r.pi == 3.0
        assert r.band == "GOOD"

    def test_wet_windings(self):
        r = compute_pi(r_1min_mohm=100.0, r_10min_mohm=80.0)
        assert r.pi < 1.0
        assert r.band == "DANGEROUS"

    def test_excellent(self):
        r = compute_pi(r_1min_mohm=50.0, r_10min_mohm=250.0)
        assert r.pi == 5.0
        assert r.band == "EXCELLENT"

    def test_out_of_range(self):
        with pytest.raises(ValueError):
            compute_pi(r_1min_mohm=50000.0, r_10min_mohm=50.0)  # > 20000
        with pytest.raises(ValueError):
            compute_pi(r_1min_mohm=-5.0, r_10min_mohm=100.0)    # negative

    def test_grounded_winding(self):
        # R=0 on either reading is a "grounded winding" FAILED result rather
        # than an exception — matches the operator's Meco-G workflow (probes
        # shorted → display shows '0'). See pi_test.compute_pi.
        r = compute_pi(r_1min_mohm=0.0, r_10min_mohm=100.0)
        assert r.band == "FAILED" and r.pi is None     # D-144: 100/0 is undefined
        r = compute_pi(r_1min_mohm=100.0, r_10min_mohm=0.0)
        assert r.band == "FAILED" and r.pi == 0.0


class TestRecommend:
    def test_high_tpqi_recommended(self):
        offer, why = recommend_pi("HIGH", s_ra_score=95)
        assert offer is True
        assert "validate" in why.lower()

    def test_low_tpqi_with_bad_ra_recommended(self):
        offer, why = recommend_pi("LOW", s_ra_score=15)
        assert offer is True
        assert "insulation" in why.lower()

    def test_med_optional(self):
        offer, _ = recommend_pi("MED", s_ra_score=50)
        assert offer is False


# ─── D-92 (PART M): IEEE 43-2013 scope + interpretability gates ────────────
class TestScopeGates:
    def test_fractional_hp_out_of_scope(self):
        r = compute_pi(r_1min_mohm=100.0, r_10min_mohm=300.0, p_rated_kw=0.55)
        assert r.ieee43_in_scope is False
        assert r.band == "OUT_OF_SCOPE"
        assert r.scope_note != ""

    def test_in_scope_at_075_kw(self):
        r = compute_pi(r_1min_mohm=100.0, r_10min_mohm=300.0, p_rated_kw=0.75)
        assert r.ieee43_in_scope is True
        assert r.band == "GOOD"

    def test_ir1_above_5000_mohm_flagged(self):
        # IEEE 43-2013 §12.2.2: IR1 > 5000 MΩ makes PI not meaningful.
        r = compute_pi(r_1min_mohm=6000.0, r_10min_mohm=12000.0,
                        p_rated_kw=1.5)
        assert r.band == "IR1_ABOVE_MEANINGFUL_THRESHOLD"
        assert "5" in r.interpretability_note
