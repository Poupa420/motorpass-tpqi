"""D-66: FFT vibration analysis."""
import numpy as np
import pytest

from app.fft_vibration import (
    analyse_vibration, bearing_fault_freqs, DEFAULT_BEARING,
)


def test_bpfo_bpfi_symmetric_about_ntimes_fr_over_2():
    """Kinematic identity: BPFO + BPFI = N · f_r (contact angle = 0)."""
    f = bearing_fault_freqs(50.0)
    assert (f["BPFO"] + f["BPFI"]) == pytest.approx(DEFAULT_BEARING["N"] * 50.0)


def test_detects_synthetic_bpfo_peak():
    """Note: at fs=100 Hz Nyquist=50 Hz; for a 2-pole motor at 2850 rpm
    (47.5 Hz shaft) BPFO≈145 Hz is ABOVE Nyquist and can't be recovered
    via aliasing. Bearing FFT via this stream is only informative for
    slow-shaft motors (f_r ≤ ~16 Hz → BPFO ≤ 50 Hz). D-66 firmware
    sample-rate upgrade queued for Session 3.  This test uses a
    reduced-shaft-freq to demonstrate the analyser itself works."""
    fs = 100.0
    t = np.arange(0, 5.0, 1.0 / fs)
    f_r = 12.0                                 # slow shaft to keep BPFO < Nyquist
    fs_dict = bearing_fault_freqs(f_r)
    signal = (0.02 * np.sin(2 * np.pi * f_r * t)
              + 0.05 * np.sin(2 * np.pi * fs_dict["BPFO"] * t))
    r = analyse_vibration(signal, fs, f_r)
    assert any(m["fault"] == "BPFO" for m in r.matched_faults)


def test_pure_tone_dominant_hz():
    fs = 100.0
    t = np.arange(0, 5.0, 1.0 / fs)
    signal = np.sin(2 * np.pi * 20.0 * t)
    r = analyse_vibration(signal, fs, 20.0)
    assert abs(r.dominant_hz - 20.0) < 1.0


def test_empty_signal_returns_zero_result():
    r = analyse_vibration([], 100.0, 50.0)
    assert r.peaks_hz == []
    assert r.total_rms_g == 0.0


def test_result_is_json_serialisable():
    import json
    fs = 100.0
    t = np.arange(0, 2.0, 1.0 / fs)
    r = analyse_vibration(np.sin(2 * np.pi * 30 * t), fs, 30.0)
    payload = json.dumps(r.as_dict())
    back = json.loads(payload)
    assert "peaks_hz" in back
