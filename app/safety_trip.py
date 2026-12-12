"""D-209 (R12): the ONE owner of the automatic SSR cut-off.

R12: "never above nameplate current … anything that could heat or stall a
winding must have an automatic SSR cut-off". Before D-209 the app only
coloured the current and temperature tiles; nothing opened the SSR except
the firmware's 5 s host-silence watchdog (D-147, still the backstop).

`SafetyTrip.check` is fed every calibrated slow sample while the SSR is ON.
It LATCHES: once tripped it keeps returning the reason until the operator
presses Reset on screen (`reset()`), and `RelayBus` refuses M1 while latched.

Thresholds (each replayed against every recorded run — D-209 log entry):
  I > I_N on OVER_I_FRAMES consecutive FRESH frames, after INRUSH_BLANK_S
  any probe > T_TRIP_C
  sweep only: V > v_ceiling + V_CEILING_TOL_V, or I rising > SWEEP_I_RISE
  above the previous step (cap-start: centrifugal switch re-engaged / stall).
"""
from __future__ import annotations

import math
from typing import Optional, Sequence

# UNSOURCED (engineering choice, D-209). Replay evidence: in all 27 recorded
# energisations of motors 24102026#1–#3 (cold start, no-load, 3×3 cycling)
# NO PZEM frame exceeded I_N, inrush included — the 200 ms frame averages the
# start out. 1 s still blanks a slow start; a stall shows up right after it.
INRUSH_BLANK_S = 1.0
# UNSOURCED (D-209): 2 frames = 0.4 s at 5 Hz — one noisy frame never trips.
OVER_I_FRAMES = 2
# DERIVED (D-65): Class F 155 °C minus 35 °C margin — the value the UI has
# labelled "HOT — over limit" since D-65; now it actually opens the SSR.
T_TRIP_C = 120.0
# D-209 replay: motor 24102026#1 logged a 2-frame MAX6675 glitch of 481 °C
# (operational run, t = 62 s). Housing temperature moves in minutes, so a
# 1 s confirmation (5 frames, same probe) costs nothing and stops that trip.
OVER_T_FRAMES = 5
# PZEM-004T v3 voltage resolution 0.1 V, accuracy ±0.5 % (≈ 1.2 V at 230 V)
# → 2 V above the ceiling is outside the meter error (D-210).
V_CEILING_TOL_V = 2.0
SWEEP_I_RISE_FRAC = 0.05     # UNSOURCED (D-209): above PZEM ±0.5 % + step noise
SWEEP_I_RISE_MIN_A = 0.05


def _finite(x) -> bool:
    return x is not None and isinstance(x, (int, float)) and math.isfinite(x)


class SafetyTrip:
    def __init__(self) -> None:
        self.reason: Optional[str] = None
        self._over = 0
        self._hot: list[int] = []

    @property
    def latched(self) -> bool:
        return self.reason is not None

    @staticmethod
    def armed_for(i_rated_a: Optional[float]) -> bool:
        """No nameplate I_N → the current trip cannot be armed → no M1 (R12)."""
        return _finite(i_rated_a) and float(i_rated_a) > 0  # type: ignore[arg-type]

    def reset(self) -> None:
        self.reason = None
        self._over = 0
        self._hot = []

    def check(self, *, since_on_s: float, i_a: float, i_fresh: bool,
              temps_c: Sequence[float], i_rated_a: Optional[float]) -> Optional[str]:
        if self.reason:
            return self.reason
        if len(self._hot) != len(temps_c):
            self._hot = [0] * len(temps_c)
        for k, t in enumerate(temps_c):
            if not _finite(t):
                continue                      # NaN: neither counts nor clears
            self._hot[k] = self._hot[k] + 1 if t > T_TRIP_C else 0
            if self._hot[k] >= OVER_T_FRAMES:
                self.reason = (f"over-temperature: probe {k + 1} at {t:.1f} °C > {T_TRIP_C:.0f} °C "
                               f"for {OVER_T_FRAMES} frames")
                return self.reason
        if not i_fresh or not _finite(i_a) or not self.armed_for(i_rated_a):
            return None                       # stale / NaN: neither trips nor clears
        if since_on_s < INRUSH_BLANK_S:
            self._over = 0
            return None
        if i_a > float(i_rated_a):            # type: ignore[arg-type]
            self._over += 1
            if self._over >= OVER_I_FRAMES:
                self.reason = (f"over-current: {i_a:.2f} A > nameplate I_N {float(i_rated_a):.2f} A "  # type: ignore[arg-type]
                               f"on {OVER_I_FRAMES} fresh frames, {since_on_s:.1f} s after M1")
        else:
            self._over = 0
        return self.reason


SWEEP_I_JUMP_FRAC = 0.25      # UNSOURCED (D-210): a jump this big = switch re-engaged / stall → latch


def sweep_check(*, v: float, i_a: float, v_ceiling: float,
                i_prev_step_a: Optional[float]) -> Optional[tuple[str, str]]:
    """Sweep-only conditions (D-210). None = carry on; ("trip", why) = open the
    SSR and LATCH; ("end", why) = open the SSR, the sweep is complete — IEEE
    114-2010 §7.3.3 stops "where further voltage reduction increases the current"."""
    if _finite(v) and v > v_ceiling + V_CEILING_TOL_V:
        return "trip", f"voltage {v:.1f} V above the ceiling {v_ceiling:.1f} V (measured mains / nameplate)"
    if _finite(i_a) and _finite(i_prev_step_a):
        prev = float(i_prev_step_a)  # type: ignore[arg-type]
        rise = i_a - prev
        if rise > SWEEP_I_JUMP_FRAC * prev:
            return "trip", (f"current jumped {i_a:.2f} A vs {prev:.2f} A at the previous step — "
                            "start switch re-engaged or rotor stalling")
        if rise > max(SWEEP_I_RISE_FRAC * prev, SWEEP_I_RISE_MIN_A):
            return "end", (f"current rose {i_a:.2f} A vs {prev:.2f} A while voltage fell — "
                           "minimum-current point reached (IEEE 114 §7.3.3); sweep ended")
    return None
