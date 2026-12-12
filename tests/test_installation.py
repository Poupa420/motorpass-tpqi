import pytest

from app.installation_test import (
    InstallationRun,
    compute_installation,
)


def _run(cond, vib, mic):
    return InstallationRun(
        condition=cond, vib_rms_mm_s=vib, mic_level_adc=mic,
        duration_s=30.0, n_samples=150, housing_c_end=55.0)


class TestVerdict:
    def test_stable(self):
        a = _run("anchored",   1.0, 400.0)
        u = _run("unanchored", 1.15, 430.0)     # ratio ≤ 1.3
        r = compute_installation(a, u)
        assert r.verdict == "STABLE"

    def test_sensitive(self):
        a = _run("anchored",   1.0, 400.0)
        u = _run("unanchored", 2.0, 500.0)      # 1.3 < 2.0 ≤ 2.5
        r = compute_installation(a, u)
        assert r.verdict == "SENSITIVE"

    def test_unstable_by_vib(self):
        a = _run("anchored",   1.0, 400.0)
        u = _run("unanchored", 3.5, 450.0)      # vib ratio 3.5 > 2.5
        r = compute_installation(a, u)
        assert r.verdict == "UNSTABLE"

    def test_unstable_by_sound(self):
        a = _run("anchored",   1.0, 400.0)
        u = _run("unanchored", 1.2, 1100.0)     # sound ratio 2.75 > 2.5
        r = compute_installation(a, u)
        assert r.verdict == "UNSTABLE"

    def test_max_ratio_is_max_of_both(self):
        a = _run("anchored",   1.0, 400.0)
        u = _run("unanchored", 1.5, 900.0)
        r = compute_installation(a, u)
        # vib ratio 1.5, sound ratio 2.25 → max = 2.25
        assert abs(r.max_ratio - 2.25) < 0.01


class TestRejects:
    def test_zero_vib_baseline_is_not_measured(self):
        """D-176: a 0.0 anchored vibration is not a measurement (frozen MPU on
        motor 24102026#1). Vibration ratio = None, verdict from sound only —
        it used to reject the whole test, while a 0.0 unanchored value slipped
        through as a real ratio of 0."""
        a = _run("anchored",   0.0, 400.0)
        u = _run("unanchored", 1.0, 400.0)
        r = compute_installation(a, u)
        assert r.vib_ratio is None and r.max_ratio == r.sound_ratio == 1.0

    def test_zero_mic_baseline_rejected(self):
        a = _run("anchored",   1.0, 0.0)
        u = _run("unanchored", 1.0, 400.0)
        with pytest.raises(ValueError):
            compute_installation(a, u)
