"""D-214 — coast-down time from the MPU vibration envelope after the SSR opens (EQ-47).

After M0 the rotor decelerates under friction + windage alone; the vibration
envelope decays with it. Coast-down time = time from switch-off until the
0.5 s-window RMS falls to COAST_FLOOR_MULT × the motor-off noise floor and
stays there for 2 windows. With rotor inertia unknown this is RANK-ONLY
(a shorter coast-down = more friction / drag). Caveats: the 1× shaft
frequency (≈ 47 Hz at 2800 rpm) is close to the 50 Hz Nyquist limit of the
100 Hz stream (D-189), and a frozen MPU (all axes constant) voids a window.
No new hardware: it uses the vibration CSV every run already writes (R12).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional

import numpy as np

WINDOW_S = 0.5                 # UNSOURCED (D-214): ≥ 25 shaft turns at 50 Hz sampling
COAST_FLOOR_MULT = 2.0         # UNSOURCED (D-214): "back in the noise" = 2× the off-floor
FROZEN_STD_G = 0.5 / 16384.0   # below half an LSB on every axis → MPU frozen (D-206 rule)
MAX_COAST_S = 60.0


@dataclass
class CoastDown:
    t_off_s: float
    coast_s: Optional[float]
    floor_g: Optional[float]
    running_rms_g: Optional[float]
    refused_reason: Optional[str]

    def as_dict(self) -> dict:
        return asdict(self)


def window_rms(t: np.ndarray, a: np.ndarray, t0: float, t1: float) -> tuple[np.ndarray, np.ndarray]:
    """(window end times, RMS of the de-meaned 3-axis signal) on [t0, t1); NaN for
    frozen or empty windows. `a` is (n, 3) in g."""
    ends, vals = [], []
    w = t0
    while w + WINDOW_S <= t1:
        m = (t >= w) & (t < w + WINDOW_S)
        seg = a[m]
        if len(seg) < 10 or np.all(seg.std(axis=0) < FROZEN_STD_G):
            vals.append(np.nan)
        else:
            d = seg - seg.mean(axis=0)
            vals.append(float(np.sqrt(np.mean(np.sum(d * d, axis=1)))))
        ends.append(w + WINDOW_S)
        w += WINDOW_S
    return np.asarray(ends), np.asarray(vals)


def coast_down(t: np.ndarray, a: np.ndarray, t_off: float, floor_g: Optional[float],
               t_next_on: Optional[float] = None) -> CoastDown:
    """EQ-47. `floor_g`: RMS with the motor OFF (median of off-windows)."""
    if floor_g is None or not np.isfinite(floor_g) or floor_g <= 0:
        return CoastDown(t_off, None, None, None, "no motor-off noise floor")
    _, run = window_rms(t, a, t_off - 5.0, t_off)
    running = float(np.nanmedian(run)) if np.any(np.isfinite(run)) else None
    if running is None or running < 3 * COAST_FLOOR_MULT * floor_g:
        return CoastDown(t_off, None, floor_g, running, "running vibration not clearly above the floor")
    t_end = t_off + MAX_COAST_S if t_next_on is None else min(t_off + MAX_COAST_S, t_next_on)
    ends, v = window_rms(t, a, t_off, t_end)
    if np.any(np.isnan(v[:4])):
        return CoastDown(t_off, None, floor_g, running, "MPU frozen / no data right after switch-off")
    below = v <= COAST_FLOOR_MULT * floor_g
    for k in range(len(v) - 1):
        if below[k] and below[k + 1]:
            return CoastDown(t_off, round(float(ends[k] - t_off), 2), floor_g, running, None)
    return CoastDown(t_off, None, floor_g, running, f"envelope not back to the floor within {t_end - t_off:.0f} s")


if __name__ == "__main__":
    # self-check: 8 s exponential-ish decay at 100 Hz
    fs, tt = 100.0, np.arange(0, 40, 0.01)
    rng = np.random.default_rng(0)
    amp = np.where(tt < 10, 0.08, 0.08 * np.clip(1 - (tt - 10) / 8.0, 0, 1)) + 0.0
    a3 = rng.normal(0, 0.002, (tt.size, 3)) + (amp * np.sin(2 * np.pi * 23 * tt))[:, None]
    cd = coast_down(tt, a3, 10.0, floor_g=0.0035)
    assert cd.coast_s is not None and 6.0 < cd.coast_s < 9.0, cd
    print("coast-down self-check OK:", cd)
