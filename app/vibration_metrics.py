"""D-89 (PART C3, C7) — vibration metrics from the continuous 100 Hz stream.

Scope statement (mandatory — from PART C2 / D-84):
    This instrumentation CANNOT detect bearing defects from vibration.
    Historical vibration data (pre-2026-08-29) is aliased because the
    firmware DLPF was at the 260 Hz POR default while sampling at 100 Hz
    (Nyquist 50 Hz). Post-D-84 firmware sets DLPF=44 Hz for the 100 Hz
    stream and DLPF=94 Hz for the 250 Hz burst — those captures are the
    only ones on which frequency claims are defensible.

Metrics implemented (per EQ-25/26/27/28 in the equation register):
    * broadband_rms    a_rms = sqrt(mean((a − mean(a))²))       # DC-removed
    * peak             |a|_max
    * crest_factor     |a|_max / a_rms
    * kurtosis         E[(a − μ)⁴] / σ⁴   (Pearson's 4th moment)
    * band_rms_low     RMS in 0.5–5 Hz   (rigid-body / mounting)
    * band_rms_mid     RMS in 5–20 Hz    (general structural)
    * velocity_rms_mms integrated to velocity with 2 Hz high-pass
                         (ISO 20816-1 severity metric, with the caveat below)

Vibration-velocity integration ISO caveat (mandatory):
    Velocity here is derived by numerical integration of accelerometer
    data. Integration amplifies low-frequency drift and offset error;
    the resulting magnitude carries substantial unquantified error and
    is reported for indicative comparison only. Primary vibration
    reporting in this study is broadband acceleration RMS ranked relative
    to the tested fleet, not calibrated velocity.

Crest factor and kurtosis are LOW-FREQUENCY DESCRIPTORS ONLY — never
labelled bearing indicators on this hardware.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import icontract
import numpy as np
from scipy.signal import butter, sosfiltfilt

SCOPE_NOTE = (
    "This instrumentation cannot detect bearing defects from vibration. "
    "Bearing-fault detection requires kHz-range sampling (envelope demod "
    "10-40 kHz). Continuous stream is 100 Hz (Nyquist 50 Hz) with DLPF=44 Hz. "
    "Historical (pre-2026-08-29) vibration files are aliased and their "
    "frequency-domain content is unrecoverable — restrict those to relative "
    "amplitude comparison only. See PART C2 / D-84."
)

VELOCITY_CAVEAT = (
    "Velocity derived by numerical integration of accelerometer data. "
    "Integration amplifies low-frequency drift and offset error; the "
    "resulting magnitude carries substantial unquantified error and is "
    "reported for indicative comparison only."
)

# D-93 (PART M) — ISO 20816-1 measurement band out-of-scope for this rig.
# Cross-confirmed 2026-09-05 via multiple secondary sources: ISO 20816-1
# defines the measurement parameter as broadband RMS velocity (mm/s) on
# the bearing housing over 10 Hz – 1000 Hz (2 Hz – 1000 Hz for low-speed
# machines below 120 rpm). This rig cannot cover that band: the continuous
# 100 Hz stream has ~40 Hz effective sample rate (Nyquist 20 Hz) with
# dominant content 1–2 Hz; the 250 Hz burst reaches 125 Hz Nyquist. Neither
# covers 10–1000 Hz. Therefore ISO zone classification is not applicable to
# this instrumentation and every vibration output must say so verbatim.
ISO_BAND_CAVEAT = (
    "Vibration measurements fall outside the ISO 20816-1 defined "
    "measurement band of 10 Hz – 1000 Hz. Continuous stream is ~40 Hz "
    "effective (Nyquist 20 Hz); 250 Hz burst reaches 125 Hz Nyquist. "
    "Therefore ISO zone classification (Zone A/B/C/D) is NOT applicable "
    "to this instrumentation. All vibration reporting is relative "
    "broadband acceleration ranked within the tested fleet."
)

# D-102: aliasing contamination for pre-firmware-fix vibration data.
# D-84 introduced the DLPF-44Hz continuous-stream setting but D-100
# uncovered that the setting was gated behind a failing WHO_AM_I check
# and never ran on hardware until the D-100 firmware re-flash. Any
# continuous-stream vibration data captured with pre-D-100 firmware
# has DLPF at the POR default 260 Hz — every frequency component up to
# 260 Hz is present in the raw signal but SAMPLED at ~40 Hz effective
# rate (Nyquist 20 Hz), aliasing everything from 20 Hz to 260 Hz into
# the 0-20 Hz band. Spectral / band-limited claims on that data are
# invalid; broadband amplitude (time-domain RMS, peak, crest factor,
# kurtosis) survives because it doesn't decompose by frequency.
ALIAS_CONTAMINATION_NOTE = (
    "ALIAS CONTAMINATED — continuous-stream vibration captured with "
    "firmware predating the D-100 DLPF fix. The MPU6050 low-pass "
    "filter was at its POR default 260 Hz while the sampling rate was "
    "~40 Hz effective; content from 20-260 Hz has folded into the "
    "0-20 Hz band. Band-limited RMS values (band_rms_low_g / "
    "band_rms_mid_g / velocity_rms_mms) are UNRELIABLE on this data "
    "and are set to None. Broadband amplitude (broadband_rms_g / "
    "peak_g / crest_factor / kurtosis) survives — those are time-"
    "domain scalars that do not depend on frequency separation. "
    "Burst captures (tag 'B') are UNAFFECTED — the burst DLPF-94 Hz "
    "write was ungated and has always run on hardware."
)


@dataclass
class VibrationMetrics:
    n_samples: int
    fs_hz_effective: float
    window_s: float
    broadband_rms_g: float
    peak_g: float
    crest_factor: float
    kurtosis: float
    band_rms_low_g: float | None    # 0.5–5 Hz; None if dlpf_applied=False
    band_rms_mid_g: float | None    # 5–20 Hz; None if dlpf_applied=False
    velocity_rms_mms: float | None  # None if dlpf_applied=False OR window too short
    # D-100 / D-102: was the DLPF-44Hz continuous-stream firmware setting
    # actually running at the time of capture. If False, spectral / band-
    # limited claims are refused (fields above forced to None).
    dlpf_applied: bool = False
    scope_note: str = SCOPE_NOTE
    velocity_caveat: str = VELOCITY_CAVEAT
    # D-93: mandatory on every vibration output — measurement band does
    # not cover ISO 20816-1's 10-1000 Hz. No ISO zone verdict emitted.
    iso_band_caveat: str = ISO_BAND_CAVEAT
    # D-102: mandatory when dlpf_applied=False.
    alias_note: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def live_window_rms_mm_s(buf) -> tuple[float | None, str]:
    """D-176: AC RMS of the live window (per-axis mean removed, so the 1 g of
    gravity drops out), as an approximate velocity at a nominal 50 Hz
    (v = a / 2πf). Returns (None, reason) when the window is not a
    measurement: any NaN sample (firmware D176 sends nan for a failed or
    frozen MPU) or zero variance (bit-identical samples = a frozen sensor;
    a live MPU at rest shows ~0.005 g noise, never exactly 0).
    Motor 24102026#1 stored 0.0 mm/s from a frozen MPU before this guard."""
    n = len(buf)
    if n == 0:
        return None, "no MPU samples"
    if any(not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)) for x, y, z in buf):
        return None, "MPU failed (nan samples in window)"
    mx = sum(b[0] for b in buf) / n
    my = sum(b[1] for b in buf) / n
    mz = sum(b[2] for b in buf) / n
    ss = sum((x - mx) ** 2 + (y - my) ** 2 + (z - mz) ** 2 for x, y, z in buf)
    if ss == 0.0:
        return None, "MPU frozen (identical samples)"
    rms_g = math.sqrt(ss / n)
    return rms_g * 9.81 * 1000 / (2 * math.pi * 50), ""


def _effective_fs(t_s: np.ndarray | None, fs_nominal_hz: float) -> float:
    if t_s is None or len(t_s) < 2:
        return fs_nominal_hz
    dt = np.diff(np.asarray(t_s, dtype=float))
    med = float(np.median(dt))
    if med <= 0:
        return fs_nominal_hz
    return 1.0 / med


def _band_rms(a: np.ndarray, fs: float, lo_hz: float, hi_hz: float) -> float:
    """RMS in a passband via 4-th order Butterworth SOS filtfilt."""
    if len(a) < 32 or fs <= 2 * hi_hz:
        # not enough samples or Nyquist too low for this band
        return float("nan")
    ny = 0.5 * fs
    lo = max(lo_hz / ny, 1e-4)
    hi = min(hi_hz / ny, 0.999)
    if hi <= lo:
        return float("nan")
    sos = butter(4, [lo, hi], btype="band", output="sos")
    y = sosfiltfilt(sos, a - a.mean())
    return float(np.sqrt(np.mean(y ** 2)))


def _velocity_rms(a_g: np.ndarray, fs: float,
                  hp_hz: float = 2.0) -> float | None:
    """Numerically integrate acceleration → velocity with a 2 Hz high-pass
    to suppress DC drift (standard ISO 20816-1 practice)."""
    if len(a_g) < 64 or fs <= 2 * hp_hz:
        return None
    a_ms2 = (a_g - a_g.mean()) * 9.80665
    # High-pass BEFORE integrating so drift doesn't accumulate
    ny = 0.5 * fs
    sos = butter(2, hp_hz / ny, btype="high", output="sos")
    a_hp = sosfiltfilt(sos, a_ms2)
    # Trapezoidal integration → m/s
    v = np.cumsum((a_hp[:-1] + a_hp[1:]) / 2.0) * (1.0 / fs)
    # Remove residual DC in velocity (should be small after HP but not zero)
    v = v - v.mean()
    return float(np.sqrt(np.mean(v ** 2)) * 1000.0)   # mm/s


@icontract.require(lambda a_g: len(a_g) >= 1, "need at least 1 sample")
@icontract.require(lambda fs_nominal_hz:
                    fs_nominal_hz > 0 and fs_nominal_hz < float("inf"),
                    "fs must be positive AND finite")
def compute_metrics(a_g: np.ndarray | list,
                     fs_nominal_hz: float = 100.0,
                     t_s: np.ndarray | list | None = None,
                     dlpf_applied: bool = False,
                     ) -> VibrationMetrics:
    """Broadband + band + velocity metrics for one axis (or magnitude vector).

    Args:
        a_g: acceleration samples in g (either single axis or
             sqrt(ax² + ay² + az²) for vector magnitude).
        fs_nominal_hz: nominal firmware rate (100 for continuous, 250 for burst).
        t_s: optional timestamp array (seconds); if supplied, effective rate
             is computed from median Δt and reported.
        dlpf_applied: True only if the MPU6050 DLPF-44Hz continuous-stream
             setting was CONFIRMED active at capture time (post-D-100
             firmware re-flash, banner reports DLPF=44Hz on boot). Default
             False — historical data pre-flash carries alias contamination
             above 20 Hz; band / velocity outputs are FORCED to None with
             an alias note on the result. See D-102 for the full
             quantification of the damage.
    """
    a = np.asarray(a_g, dtype=float)
    if a.size < 8:
        return VibrationMetrics(
            n_samples=int(a.size), fs_hz_effective=fs_nominal_hz,
            window_s=0.0,
            broadband_rms_g=float("nan"), peak_g=float("nan"),
            crest_factor=float("nan"), kurtosis=float("nan"),
            band_rms_low_g=None, band_rms_mid_g=None,
            velocity_rms_mms=None,
            dlpf_applied=dlpf_applied,
            alias_note=("" if dlpf_applied else ALIAS_CONTAMINATION_NOTE),
        )
    fs = _effective_fs(np.asarray(t_s) if t_s is not None else None,
                       fs_nominal_hz)
    window = a.size / fs
    a0 = a - a.mean()
    rms = float(np.sqrt(np.mean(a0 ** 2)))
    peak = float(np.max(np.abs(a0)))
    crest = peak / rms if rms > 0 else float("nan")
    if rms > 0:
        kurt = float(np.mean(a0 ** 4) / (rms ** 4))
    else:
        kurt = float("nan")
    # D-102: refuse spectral / band-limited claims on alias-contaminated data.
    if dlpf_applied:
        band_low = _band_rms(a, fs, 0.5, 5.0)
        band_mid = _band_rms(a, fs, 5.0, 20.0)
        v_rms = _velocity_rms(a, fs)
        band_low_out = round(band_low, 5) if not np.isnan(band_low) else None
        band_mid_out = round(band_mid, 5) if not np.isnan(band_mid) else None
        v_rms_out = round(v_rms, 4) if v_rms is not None else None
    else:
        band_low_out = None
        band_mid_out = None
        v_rms_out = None
    return VibrationMetrics(
        n_samples=int(a.size),
        fs_hz_effective=round(fs, 3),
        window_s=round(window, 3),
        broadband_rms_g=round(rms, 5),
        peak_g=round(peak, 5),
        crest_factor=round(crest, 3) if not np.isnan(crest) else float("nan"),
        kurtosis=round(kurt, 3) if not np.isnan(kurt) else float("nan"),
        band_rms_low_g=band_low_out,
        band_rms_mid_g=band_mid_out,
        velocity_rms_mms=v_rms_out,
        dlpf_applied=dlpf_applied,
        alias_note=("" if dlpf_applied else ALIAS_CONTAMINATION_NOTE),
    )


def compute_metrics_triaxial(ax_g, ay_g, az_g,
                              fs_nominal_hz: float = 100.0,
                              t_s=None) -> dict:
    """Per-axis + vector-magnitude metrics for a 3-axis capture."""
    mag = np.sqrt(np.asarray(ax_g)**2 + np.asarray(ay_g)**2 + np.asarray(az_g)**2)
    return {
        "ax": compute_metrics(ax_g, fs_nominal_hz, t_s).as_dict(),
        "ay": compute_metrics(ay_g, fs_nominal_hz, t_s).as_dict(),
        "az": compute_metrics(az_g, fs_nominal_hz, t_s).as_dict(),
        "magnitude": compute_metrics(mag, fs_nominal_hz, t_s).as_dict(),
        "scope_note": SCOPE_NOTE,
        "velocity_caveat": VELOCITY_CAVEAT,
        "iso_band_caveat": ISO_BAND_CAVEAT,
    }


if __name__ == "__main__":
    # Ponytail self-check
    fs = 100.0
    t = np.arange(0, 10.0, 1.0 / fs)
    a = 0.5 * np.sin(2 * np.pi * 3.0 * t) + 0.1 * np.sin(2 * np.pi * 15.0 * t)
    m = compute_metrics(a, fs, t)
    # RMS of 0.5 sin + 0.1 sin at different freqs = sqrt(0.5²/2 + 0.1²/2) ≈ 0.36
    assert 0.30 < m.broadband_rms_g < 0.40, m
    # Low band (0.5-5 Hz) picks up the 3 Hz component
    assert m.band_rms_low_g > 0.25
    # Mid band (5-20 Hz) picks up the 15 Hz component
    assert m.band_rms_mid_g > 0.05
    print(f"broadband RMS = {m.broadband_rms_g} g, crest = {m.crest_factor}, "
          f"kurtosis = {m.kurtosis}, low = {m.band_rms_low_g} g, "
          f"mid = {m.band_rms_mid_g} g, v = {m.velocity_rms_mms} mm/s")
