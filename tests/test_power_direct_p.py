"""D-41 audit-fix #12: power_analysis prefers PZEM-direct P over V·I·PF.

The PZEM v3 measures real power on its DSP by integrating V(t)·I(t) over
a mains cycle — accuracy spec ±1 %. Recomputing P as V_median × I_median ×
PF_median from separately-sampled channels drifts 1–2 % depending on how
the sample timestamps align. That drift then propagates as "constant loss"
into every downstream efficiency calc.

These tests prove:
  1. When p_in_w is passed, it's used (not V·I·PF).
  2. When p_in_w is None or ≤ 0, fallback to V·I·PF (old behaviour preserved).
"""
from app.power_analysis import analyse_loaded, analyse_no_load


class TestNoLoadPreferDirectP:
    def test_uses_direct_p_when_provided(self):
        # Contrived: V·I·PF would give 200 W; direct P is 250 W.
        # If the fix works, measured_no_load_input_w should be 250, not 200.
        r = analyse_no_load(
            v_v=200.0, i_a=5.0, pf=0.20,          # V·I·PF = 200 W
            r_cold_ohm=2.0,
            i_rated_a=8.0, p_rated_kw=1.5,
            p_in_w=250.0,                          # direct = 250 W
        )
        assert r.measured_no_load_input_w == 250.0

    def test_falls_back_to_v_i_pf_when_p_in_w_none(self):
        r = analyse_no_load(
            v_v=230.0, i_a=0.5, pf=0.30,
            r_cold_ohm=2.0,
            i_rated_a=8.0, p_rated_kw=1.5,
            # p_in_w omitted
        )
        expected = 230.0 * 0.5 * 0.30    # V·I·PF fallback
        assert abs(r.measured_no_load_input_w - expected) < 0.1

    def test_falls_back_when_p_in_w_zero(self):
        """PZEM warming-up window streams P=0 for the first tick — must
        fall back to V·I·PF rather than record 0 W as "measured input"."""
        r = analyse_no_load(
            v_v=230.0, i_a=0.5, pf=0.30,
            r_cold_ohm=2.0,
            i_rated_a=8.0, p_rated_kw=1.5,
            p_in_w=0.0,
        )
        expected = 230.0 * 0.5 * 0.30
        assert abs(r.measured_no_load_input_w - expected) < 0.1


class TestLoadedPreferDirectP:
    def test_uses_direct_p_when_provided(self):
        r = analyse_loaded(
            v_v=230.0, i_a=2.0, pf=0.85,          # V·I·PF = 391 W
            r_cold_ohm=2.0, p_no_load_w=50.0, t_hot_c=40.0,
            p_in_w=450.0,                          # direct = 450 W
        )
        assert r.input_power_w == 450.0

    def test_falls_back_to_v_i_pf_when_p_in_w_none(self):
        r = analyse_loaded(
            v_v=230.0, i_a=2.0, pf=0.85,
            r_cold_ohm=2.0, p_no_load_w=50.0, t_hot_c=40.0,
        )
        expected = 230.0 * 2.0 * 0.85
        assert abs(r.input_power_w - expected) < 0.1
