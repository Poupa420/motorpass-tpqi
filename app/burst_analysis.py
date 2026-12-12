"""D-89 (PART C6) — 250 Hz burst FFT analysis.

Post-D-84 firmware: 2 s burst at 250 Hz with DLPF=94 Hz → Nyquist 125 Hz,
frequency resolution 0.5 Hz. Windowed rFFT (Hann) yields amplitude spectrum;
extract 1×, 2×, 3× of the shaft frequency (from the nameplate rpm; no speed sensor, R12).

Diagnostic mapping (each cited to a rotating-machinery reference):
  * Dominant 1× shaft → UNBALANCE
      Randall, *Vibration-based Condition Monitoring*, Wiley 2011, ch 5.2.
      Also ISO 20816-1:2016 §5.2 acknowledges 1× as the unbalance signature.
  * Dominant 2× shaft → MISALIGNMENT
      Randall ch 5.3; standard rotor-dynamics textbook material (Vance,
      *Rotordynamics of Turbomachinery*, Wiley 1988 §7.4).
  * Harmonic series (2×, 3×, 4×...) with elevated broadband → MECHANICAL
    LOOSENESS.
      Randall ch 5.4.

Explicitly NOT diagnosed here (see PART C2 scope statement):
  * Bearing defects — kHz sampling required. BPFO/BPFI/FTF/BSF for a
    typical 6203 bearing at 47.5 Hz shaft = 145/235/18/96 Hz; only FTF
    falls below the 125 Hz Nyquist and even that is confounded with any
    real signal at that frequency.

Nyquist-based harmonic exclusion is mandatory: a shaft harmonic above
Nyquist is aliased and MUST be excluded, not reported.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np

BURST_SCOPE_NOTE = (
    "250 Hz burst, Nyquist 125 Hz, DLPF 94 Hz (post-D-84 firmware). "
    "Only shaft harmonics BELOW Nyquist are recoverable. A 2-pole motor "
    "at 50 Hz mains (shaft ≈ 47.5 Hz) has 2× at 95 Hz (in-band) and 3× "
    "at 142 Hz (ABOVE Nyquist — must be excluded). A 4-pole motor "
    "(shaft ≈ 23.75 Hz) has 1× at 24, 2× at 47, 3× at 71, 4× at 95 Hz — "
    "all in-band. Bearing-defect frequencies require kHz sampling (see "
    "PART C2)."
)


@dataclass
class HarmonicPeak:
    order: int              # 1, 2, 3
    expected_hz: float
    measured_hz: float | None
    amplitude: float | None
    in_band: bool           # False if expected_hz > Nyquist → excluded


@dataclass
class BurstResult:
    n_samples: int
    fs_hz: float
    duration_s: float
    freq_resolution_hz: float
    nyquist_hz: float
    shaft_hz_assumed: float
    top_peaks_hz: list[float]
    top_peaks_amp: list[float]
    harmonics: list[HarmonicPeak]
    dominant_verdict: str   # e.g. "1× dominant → unbalance suggested"
    scope_note: str = BURST_SCOPE_NOTE

    def as_dict(self) -> dict:
        return {**asdict(self),
                "harmonics": [asdict(h) for h in self.harmonics]}


def _match_peak(spec: np.ndarray, freqs: np.ndarray,
                 target_hz: float, tol_hz: float = 1.5,
                 ) -> tuple[float | None, float | None]:
    """Return (measured_hz, amplitude) at the FFT bin closest to target,
    within tol_hz. None if no bin in range."""
    if target_hz <= 0 or target_hz >= freqs[-1]:
        return None, None
    mask = np.abs(freqs - target_hz) <= tol_hz
    if not mask.any():
        return None, None
    idx = np.where(mask)[0]
    best = idx[np.argmax(spec[idx])]
    return float(freqs[best]), float(spec[best])


def analyse_burst(a_g: np.ndarray | list,
                   fs_hz: float,
                   shaft_hz: float,
                   top_k: int = 10,
                   ) -> BurstResult:
    """FFT one burst axis (or magnitude vector) and extract 1×/2×/3× harmonics.

    Args:
        a_g: burst samples in g.
        fs_hz: sample rate (250 for the D-84 burst).
        shaft_hz: measured shaft rotational frequency (RPM/60), from
                  the nameplate (no speed sensor on the rig, R12).
    """
    a = np.asarray(a_g, dtype=float)
    if a.size < 32:
        return BurstResult(
            n_samples=int(a.size), fs_hz=fs_hz, duration_s=0.0,
            freq_resolution_hz=float("nan"), nyquist_hz=fs_hz / 2,
            shaft_hz_assumed=shaft_hz,
            top_peaks_hz=[], top_peaks_amp=[], harmonics=[],
            dominant_verdict="INSUFFICIENT_SAMPLES",
        )
    nyquist = fs_hz / 2.0
    a0 = a - a.mean()
    win = np.hanning(a.size)
    # Amplitude normalisation: for a real sinusoid of amplitude A, a Hann-
    # windowed rFFT peak has magnitude A · N / 2 · (window_gain); we
    # divide by (N/2) and by the coherent gain of the Hann window (0.5)
    # to recover A. Sum: divide by (N * 0.25).
    spec_raw = np.abs(np.fft.rfft(a0 * win)) / (a.size * 0.25)
    freqs = np.fft.rfftfreq(a.size, d=1.0 / fs_hz)

    # Top-K by amplitude, excluding DC bin
    order = np.argsort(spec_raw[1:])[-top_k:][::-1] + 1
    top_hz = [round(float(freqs[i]), 3) for i in order]
    top_amp = [round(float(spec_raw[i]), 5) for i in order]

    harmonics: list[HarmonicPeak] = []
    for k in (1, 2, 3):
        expected = k * shaft_hz
        # tolerance = ±2 · freq_resolution
        tol = 2.0 * (freqs[1] - freqs[0])
        if expected >= nyquist:
            harmonics.append(HarmonicPeak(
                order=k, expected_hz=round(expected, 3),
                measured_hz=None, amplitude=None, in_band=False,
            ))
            continue
        m_hz, m_amp = _match_peak(spec_raw, freqs, expected, tol)
        harmonics.append(HarmonicPeak(
            order=k, expected_hz=round(expected, 3),
            measured_hz=round(m_hz, 3) if m_hz is not None else None,
            amplitude=round(m_amp, 5) if m_amp is not None else None,
            in_band=True,
        ))

    # Dominant-harmonic verdict
    amp_1 = next((h.amplitude for h in harmonics if h.order == 1 and h.amplitude), 0.0) or 0.0
    amp_2 = next((h.amplitude for h in harmonics if h.order == 2 and h.amplitude), 0.0) or 0.0
    amp_3 = next((h.amplitude for h in harmonics if h.order == 3 and h.amplitude), 0.0) or 0.0
    if amp_1 == amp_2 == amp_3 == 0.0:
        verdict = "NO_HARMONICS_MATCHED"
    elif amp_1 > 1.5 * max(amp_2, amp_3):
        verdict = "1× dominant → unbalance suggested (Randall 2011 ch 5.2)"
    elif amp_2 > 1.5 * max(amp_1, amp_3):
        verdict = "2× dominant → misalignment suggested (Randall 2011 ch 5.3)"
    elif amp_1 > 0 and amp_2 > 0 and amp_3 > 0:
        verdict = ("Harmonic series present → mechanical looseness "
                   "possible (Randall 2011 ch 5.4)")
    else:
        verdict = "No clear dominance — inspect top peaks"

    return BurstResult(
        n_samples=int(a.size),
        fs_hz=fs_hz,
        duration_s=round(a.size / fs_hz, 3),
        freq_resolution_hz=round(freqs[1] - freqs[0], 4),
        nyquist_hz=nyquist,
        shaft_hz_assumed=shaft_hz,
        top_peaks_hz=top_hz,
        top_peaks_amp=top_amp,
        harmonics=harmonics,
        dominant_verdict=verdict,
    )


if __name__ == "__main__":
    fs = 250.0; dur = 2.0
    t = np.arange(0, dur, 1.0 / fs)
    # Simulate a 4-pole motor: shaft ~ 24 Hz, dominant 2× at 48 Hz (misalignment)
    shaft = 24.0
    signal = (0.05 * np.sin(2 * np.pi * shaft * t)               # 1×
              + 0.20 * np.sin(2 * np.pi * 2 * shaft * t)         # 2× (dominant)
              + 0.03 * np.sin(2 * np.pi * 3 * shaft * t)         # 3×
              + 0.005 * np.random.randn(t.size))
    r = analyse_burst(signal, fs, shaft)
    print(f"resolution = {r.freq_resolution_hz} Hz, nyquist = {r.nyquist_hz} Hz")
    for h in r.harmonics:
        print(f"  {h.order}× expected {h.expected_hz} Hz, measured "
              f"{h.measured_hz}, amp {h.amplitude}, in_band {h.in_band}")
    print(r.dominant_verdict)
    assert "misalignment" in r.dominant_verdict
