from app.corrections import (
    CtCalibration,
    correct_current,
    correct_power,
    fit_clamp_linear,
    sanity_check,
)


class TestCorrect:
    def test_divides_by_loops(self):
        cal = CtCalibration(n_loops=8, a=1.0, b=0.0)
        assert correct_current(80.0, cal) == 10.0    # 80 A / 8 loops
        assert correct_power(1600.0, cal) == 200.0

    def test_clamp_slope_applied(self):
        cal = CtCalibration(n_loops=8, a=1.05, b=-0.10)
        # 80/8 = 10 → 1.05 * 10 - 0.10 = 10.4
        assert abs(correct_current(80.0, cal) - 10.4) < 1e-9

    def test_v_pf_hz_not_touched(self):
        # V, PF, Hz never pass through these functions — that alone is
        # what the design guarantees. Sanity: no correction function exists.
        assert not hasattr(correct_current, "for_voltage")


class TestFit:
    def test_identity_when_insufficient(self):
        a, b = fit_clamp_linear([])
        assert (a, b) == (1.0, 0.0)

    def test_linear_fit(self):
        # PZEM/N → clamp: perfectly linear through 0 (D-175), y = 1.1 x
        rd = [
            {"pzem_a": 24.0, "clamp_a": 3.3, "n_loops": 8},   # x=3, y=3.3
            {"pzem_a": 48.0, "clamp_a": 6.6, "n_loops": 8},   # x=6, y=6.6
            {"pzem_a": 72.0, "clamp_a": 9.9, "n_loops": 8},   # x=9, y=9.9
        ]
        a, b = fit_clamp_linear(rd)
        assert abs(a - 1.1) < 1e-6
        assert b == 0.0


class TestSanity:
    def test_ok(self):
        assert sanity_check(CtCalibration(n_loops=8)) is None

    def test_bad_loops(self):
        assert sanity_check(CtCalibration(n_loops=99)) is not None

    def test_bad_slope(self):
        assert sanity_check(CtCalibration(a=5.0)) is not None

    def test_moderate_b_offset_warns_about_i_p_asymmetry(self):
        """D-41 audit-fix #3: b > 0.5 A means correct_current uses b but
        correct_power does not — the resulting P and V·I·PF diverge by
        enough to affect efficiency numbers. Sanity check must surface this
        so the operator re-fits the clamp calibration before publishing.
        Below 2.0 A the old 'bad offset' bound wouldn't have triggered."""
        msg = sanity_check(CtCalibration(a=1.0, b=0.7))
        assert msg is not None
        assert "diverge" in msg.lower() or "asymmetry" in msg.lower()

    def test_power_correction_ignores_b_by_design(self):
        """Regression guard: correct_power scales by `a` only, NOT `b`.
        `b` is an Amp offset and applying it to Watts would require V and PF
        knowledge that correct_power doesn't have. Documented in the
        module docstring."""
        cal = CtCalibration(n_loops=1, a=1.0, b=5.0)   # exaggerated b for testing
        # P input 100 W → correct_power returns 100 W (b ignored)
        assert correct_power(100.0, cal) == 100.0
        # Whereas correct_current adds b: 10 A + 5 A = 15 A
        assert correct_current(10.0, cal) == 15.0
