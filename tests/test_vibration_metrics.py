"""D-89 (PART C3 / C6 / C7) — vibration metrics + burst FFT + integration."""
from math import sqrt

import numpy as np
import pytest

from app.vibration_metrics import (
    SCOPE_NOTE, VELOCITY_CAVEAT,
    compute_metrics, compute_metrics_triaxial,
)
from app.burst_analysis import analyse_burst, BURST_SCOPE_NOTE


# ─── C3: broadband RMS / crest / kurtosis ────────────────────────────────────
def test_broadband_rms_matches_sine_identity():
    """Pure sine amplitude A → RMS = A/√2."""
    fs = 100.0
    t = np.arange(0, 4.0, 1.0 / fs)
    A = 1.0
    a = A * np.sin(2 * np.pi * 8.0 * t)
    m = compute_metrics(a, fs, t)
    assert abs(m.broadband_rms_g - A / sqrt(2)) < 0.02


def test_crest_factor_of_sine_is_sqrt2():
    fs = 100.0
    t = np.arange(0, 4.0, 1.0 / fs)
    a = 2.0 * np.sin(2 * np.pi * 8.0 * t)
    m = compute_metrics(a, fs, t)
    assert abs(m.crest_factor - sqrt(2)) < 0.02


def test_kurtosis_of_gaussian_is_3():
    rng = np.random.default_rng(0)
    a = rng.normal(size=50_000)
    m = compute_metrics(a, 100.0)
    assert abs(m.kurtosis - 3.0) < 0.1


def test_scope_note_is_carried_on_every_output():
    m = compute_metrics(np.zeros(200), 100.0)
    assert "cannot detect bearing" in m.scope_note.lower()


# ─── C7: velocity integration + ISO caveat ───────────────────────────────────
def test_velocity_carries_caveat():
    # D-102: velocity is a spectral / band-limited claim; only emitted
    # when dlpf_applied=True (post-D-100 firmware re-flash).
    fs = 100.0
    t = np.arange(0, 4.0, 1.0 / fs)
    a = 0.05 * np.sin(2 * np.pi * 8.0 * t)          # 8 Hz sine at 0.05 g
    m = compute_metrics(a, fs, t, dlpf_applied=True)
    assert m.velocity_rms_mms is not None
    assert m.velocity_rms_mms > 0
    assert "Integration amplifies" in m.velocity_caveat


def test_alias_contamination_refuses_band_when_dlpf_not_applied():
    """D-102: band / velocity outputs must be None on alias-contaminated
    (pre-D-100-firmware) captures. Broadband RMS still valid."""
    fs = 100.0
    t = np.arange(0, 4.0, 1.0 / fs)
    a = 0.05 * np.sin(2 * np.pi * 8.0 * t)
    m = compute_metrics(a, fs, t, dlpf_applied=False)
    assert m.band_rms_low_g is None
    assert m.band_rms_mid_g is None
    assert m.velocity_rms_mms is None
    assert m.broadband_rms_g > 0
    assert m.dlpf_applied is False
    assert "ALIAS CONTAMINATED" in m.alias_note


def test_velocity_none_when_window_too_short():
    m = compute_metrics(np.zeros(10), 100.0)
    assert m.velocity_rms_mms is None


# ─── C6: burst FFT ───────────────────────────────────────────────────────────
def test_burst_extracts_1x_2x_3x_at_4pole():
    fs = 250.0; dur = 2.0
    t = np.arange(0, dur, 1.0 / fs)
    shaft = 24.0                    # 4-pole ~1440 rpm
    a = (0.20 * np.sin(2 * np.pi * shaft * t)
         + 0.05 * np.sin(2 * np.pi * 2 * shaft * t)
         + 0.03 * np.sin(2 * np.pi * 3 * shaft * t))
    r = analyse_burst(a, fs, shaft)
    assert abs(r.freq_resolution_hz - 0.5) < 1e-6
    assert all(h.in_band for h in r.harmonics)
    assert "unbalance" in r.dominant_verdict


def test_burst_excludes_2pole_3x_above_nyquist():
    """A 2-pole motor at 50 Hz → shaft 47.5 Hz → 3× = 142.5 Hz > Nyquist 125."""
    fs = 250.0; dur = 2.0
    t = np.arange(0, dur, 1.0 / fs)
    shaft = 47.5
    a = 0.10 * np.sin(2 * np.pi * shaft * t)
    r = analyse_burst(a, fs, shaft)
    third = [h for h in r.harmonics if h.order == 3][0]
    assert third.in_band is False
    assert third.measured_hz is None
    assert BURST_SCOPE_NOTE in r.scope_note


def test_burst_dominant_2x_flags_misalignment():
    fs = 250.0; dur = 2.0
    t = np.arange(0, dur, 1.0 / fs)
    shaft = 24.0
    a = (0.05 * np.sin(2 * np.pi * shaft * t)
         + 0.20 * np.sin(2 * np.pi * 2 * shaft * t))
    r = analyse_burst(a, fs, shaft)
    assert "misalignment" in r.dominant_verdict


# ─── Triaxial wrapper ────────────────────────────────────────────────────────
def test_triaxial_returns_all_four_axes():
    fs = 100.0
    t = np.arange(0, 3.0, 1.0 / fs)
    ax = 0.1 * np.sin(2 * np.pi * 5 * t)
    ay = 0.05 * np.sin(2 * np.pi * 5 * t + np.pi / 3)
    az = 0.02 * np.random.default_rng(1).normal(size=t.size)
    r = compute_metrics_triaxial(ax, ay, az, fs, t)
    for k in ("ax", "ay", "az", "magnitude"):
        assert k in r and r[k]["broadband_rms_g"] > 0
    assert r["scope_note"] == SCOPE_NOTE
    assert r["velocity_caveat"] == VELOCITY_CAVEAT
