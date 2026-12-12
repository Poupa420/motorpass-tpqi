import pytest
from app.sub_b_efficiency import compute_sub_b, recommend_sub_b


class TestCompute:
    def test_reasonable_pump(self):
        # A small SP pump doing 2 bar with 25 L/min at 250 W in
        r = compute_sub_b(p_in_closed_w=180.0, bar_closed=6.0,
                          p_in_open_w=250.0, bar_open=2.0,
                          flow_lpm=25.0)
        # P_hyd = 998.2 · 9.81 · (2 · 10.197) · (25 / 60000)
        #       = 998.2 · 9.81 · 20.394 · 4.167e-4  ≈  83.2 W
        assert 75 < r.p_hyd_w < 95
        # η ≈ 83 / 250 ≈ 33 %
        assert 25 < r.eff_combined < 40
        assert r.notes == ""

    def test_impossible_efficiency_flagged(self):
        # Way overstated flow → impossible η
        r = compute_sub_b(p_in_closed_w=180.0, bar_closed=6.0,
                          p_in_open_w=100.0, bar_open=10.0,
                          flow_lpm=200.0)
        assert r.eff_combined > 100
        assert "impossible" in r.notes.lower()

    def test_bar_gauge_inversion_flagged(self):
        # Bar closed < bar open — the gauge is probably plumbed backwards
        r = compute_sub_b(p_in_closed_w=180.0, bar_closed=1.0,
                          p_in_open_w=250.0, bar_open=6.0,
                          flow_lpm=25.0)
        assert "bar_closed" in r.notes.lower()

    def test_zero_power_rejected(self):
        with pytest.raises(ValueError):
            compute_sub_b(0.0, 1.0, 0.0, 1.0, 20.0)


class TestRecommend:
    def test_no_pump_skips(self):
        offer, style, why = recommend_sub_b("HIGH", has_pump=False)
        assert offer is False
        assert style == "skip"

    def test_high_pumped_recommended(self):
        offer, style, _ = recommend_sub_b("HIGH", has_pump=True)
        assert offer is True
        assert style == "green"

    def test_med_pumped_neutral(self):
        offer, style, _ = recommend_sub_b("MED", has_pump=True)
        assert offer is True
        assert style == "neutral"

    def test_low_pumped_neutral(self):
        offer, style, _ = recommend_sub_b("LOW", has_pump=True)
        assert offer is True
        assert style == "neutral"
