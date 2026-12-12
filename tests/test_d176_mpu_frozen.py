"""D-176: a frozen or failed MPU is not a measurement.

Motor 24102026#1: the MPU froze while the bolts were loosened; every V row
afterwards was the same stale triple, the live RMS of that window was 0.0 and
the installation test stored unanchored vib_rms_mm_s = 0.0 as if measured."""
import math
import random

import pytest

from app.installation_test import InstallationRun, compute_installation
from app.validator import VibSample, parse_line
from app.vibration_metrics import live_window_rms_mm_s


def test_frozen_window_is_none_with_reason():
    rms, why = live_window_rms_mm_s([(0.9919, -0.0795, 0.0836)] * 100)
    assert rms is None and "frozen" in why


def test_nan_window_is_none_with_reason():
    buf = [(0.99 + random.gauss(0, 0.005), 0.0, 0.08)] * 50 + [(math.nan,) * 3] * 50
    rms, why = live_window_rms_mm_s(buf)
    assert rms is None and "failed" in why


def test_real_noisy_window_gives_a_number():
    rnd = random.Random(1)
    buf = [(0.99 + rnd.gauss(0, 0.005), -0.08 + rnd.gauss(0, 0.005), 0.08 + rnd.gauss(0, 0.005))
           for _ in range(100)]
    rms, why = live_window_rms_mm_s(buf)
    # independent: AC g-RMS ≈ √3·0.005 g → v = a/(2π·50 Hz) in mm/s
    expect = math.sqrt(3) * 0.005 * 9.81 * 1000 / (2 * math.pi * 50)
    assert rms is not None and why == "" and 0.7 * expect < rms < 1.3 * expect


def test_nan_v_row_kept_not_rejected():
    s = parse_line("V,0.0000,0.0000,0.0000,nan,nan,nan")
    assert isinstance(s, VibSample) and math.isnan(s.ax2)


def _run(cond, vib, mic=1000.0):
    return InstallationRun(condition=cond, vib_rms_mm_s=vib, mic_level_adc=mic,
                           duration_s=30.0, n_samples=0 if vib is None else 3000,
                           housing_c_end=40.0)


def test_installation_without_unanchored_vibration_has_no_vib_ratio():
    r = compute_installation(_run("anchored", 5.8, 5495.0), _run("unanchored", None, 8511.0))
    assert r.vib_ratio is None and r.sound_ratio == pytest.approx(1.549, abs=1e-3)
    assert r.max_ratio == r.sound_ratio and "not measured" in r.plain_note


def test_installation_zero_vibration_is_not_a_measurement():
    r = compute_installation(_run("anchored", 5.8, 5495.0), _run("unanchored", 0.0, 8511.0))
    assert r.vib_ratio is None


def test_diagnostics_accepts_unmeasured_vib_ratio(tmp_path):
    from types import SimpleNamespace

    from app.diagnostics import build_primitives
    from tests.test_diagnostics import _fake_ctx, _fake_mf, _fake_nameplate
    ctx = _fake_ctx(installation_result=SimpleNamespace(vib_ratio=None, sound_ratio=1.549))
    prim = build_primitives(ctx, _fake_mf(tmp_path), _fake_nameplate())
    assert prim.vib_ratio is None and prim.sound_ratio == 1.549


def test_subd_phase_with_any_failed_window_is_not_measured():
    """A median of the windows before a freeze must not pass for the phase."""
    from types import SimpleNamespace

    from app.ui.test_screen import TestScreen
    logs = []
    ns = SimpleNamespace(_inst_vib_failed=3, _inst_vib_samples=[5.7, 5.8, 5.9],
                         mf=SimpleNamespace(log=logs.append), _median=TestScreen._median)
    assert TestScreen._phase_vib(ns) is None and "NOT measured" in logs[0]
    ns._inst_vib_failed = 0
    assert TestScreen._phase_vib(ns) == 5.8
