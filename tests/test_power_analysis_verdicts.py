"""D-41 audit-fix #10: power_analysis POOR verdict text must not point
operators at 'T_cable vs T_fan/T_shaft localised heating' — T_cable is baseline hot per
D-40 (T_cable sits over the winding-cable exit path; every motor shows it).

Structural test: iterate the verdict strings on a POOR-band scenario and
assert none of them mention T_cable in a diagnostic capacity."""

from app.power_analysis import analyse_loaded, analyse_no_load


class TestVerdictText:
    def test_noload_poor_verdict_no_t3_diagnostic_wording(self):
        """Force a POOR band by feeding low load-factor equivalent."""
        # A 1.5 kW motor with pathologically high R_cold → projected copper
        # loss dominates → efficiency crashes below the 0.60 POOR band.
        r = analyse_no_load(
            v_v=230.0, i_a=0.5, pf=0.30,
            r_cold_ohm=30.0,      # 15× the healthy value for this class
            i_rated_a=8.0, p_rated_kw=1.5,
        )
        text = " ".join(r.verdicts).lower()
        # Must be POOR band for the test to be meaningful
        assert r.efficiency_band == "POOR", (
            f"scenario didn't hit POOR — got {r.efficiency_band}. "
            "Adjust inputs to guarantee POOR band coverage.")
        # No diagnostic use of T_cable vs T_fan/T_shaft comparison
        assert "t3 vs t1" not in text
        assert "t3 vs t1/t2" not in text
        assert "localised heating on t3" not in text
        # Should still mention megger + hand-spin + Sub-D as ACTUAL
        # diagnostic paths (D-39/D-40 aligned).
        assert "megger" in text
        assert "vibration ratio" in text or "sub-d" in text or "radial" in text

    def test_loaded_poor_verdict_no_t3_diagnostic_wording(self):
        """Force POOR under loaded: 6 A at PF 0.35 with high R_cold → most of
        input goes to copper loss. D-142: constant loss 100 W keeps the energy
        balance possible (311 + 100 < 483 W → η ≈ 15 %); the old 200 W case was
        an impossible balance that only read POOR through the removed clamp."""
        r = analyse_loaded(
            v_v=230.0, i_a=6.0, pf=0.35,
            r_cold_ohm=8.0,
            p_no_load_w=100.0, t_hot_c=40.0,
        )
        text = " ".join(r.verdicts).lower()
        assert r.efficiency_band == "POOR"
        assert "t3 vs t1" not in text
        assert "t3 vs t1/t2" not in text
        assert "localised heating on t3" not in text
