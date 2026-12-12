"""Thermal-state tracker (COWORK §7-8, deviations D-08).

Decides whether the motor is COLD (safe for the cold-block tests) from live
sensors — the operator is never asked to guess.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import Optional

from .config import COLD_MARGIN_C, COLD_MIN_REST_MIN


@dataclass
class GateStatus:
    is_cold_by_sensor: bool
    max_housing_c: float
    ambient_c: float
    margin_c: float                  # max_housing - ambient
    rest_seconds: float
    rest_ok: bool
    operator_confirmed: bool = False

    @property
    def all_gates_pass(self) -> bool:
        return self.is_cold_by_sensor and self.rest_ok and self.operator_confirmed


class ThermalGate:
    """Feed housing temps + ambient. Ask can_start_cold() to gate cold tests."""

    def __init__(self,
                 cold_margin_c: float = COLD_MARGIN_C,
                 min_rest_min: float = COLD_MIN_REST_MIN):
        self.cold_margin_c = cold_margin_c
        self.min_rest_min = min_rest_min
        self._last_energised: Optional[float] = None
        # D-155: nothing measured yet is NaN (R3), not 0 °C housing / 25 °C ambient
        self._latest_temps: tuple[float, float, float] = (float("nan"),) * 3
        self._latest_ambient: float = float("nan")
        self._operator_confirmed_off_long = False

    # ---- feeds
    def feed_temps(self, t1: float, t2: float, t3: float, tamb: float) -> None:
        self._latest_temps = (t1, t2, t3)
        self._latest_ambient = tamb

    def note_energised(self) -> None:
        """Call when the motor is ENERGISED. Resets the rest-timer."""
        self._last_energised = monotonic()
        self._operator_confirmed_off_long = False   # invalidate any old confirm

    def note_de_energised(self) -> None:
        """Call when the motor is switched OFF — starts the rest-timer."""
        self._last_energised = monotonic()

    def confirm_operator_ok(self) -> None:
        """Operator clicked 'yes, motor has been off a long time'."""
        self._operator_confirmed_off_long = True

    def mark_arrived_cold(self) -> None:
        """Fast path (D-10 §): motor came off the workshop shelf at ambient.
        Zeros the rest-timer requirement without lying about the sensor gate."""
        # Set last_energised far enough back that any rest-time requirement passes.
        self._last_energised = monotonic() - 1e9

    # ---- queries
    def status(self) -> GateStatus:
        # D-55 (G-5): filter NaN channels (probe unplugged per D-41). If
        # ALL channels are NaN we cannot decide — return "not cold" so
        # the operator sees a clear block message.
        import math
        valid = [t for t in self._latest_temps if not math.isnan(t)]
        if not valid or math.isnan(self._latest_ambient):
            t_max = float("nan")
            margin = float("nan")
            cold_by_sensor = False
        else:
            t_max = max(valid)
            margin = t_max - self._latest_ambient
            cold_by_sensor = margin <= self.cold_margin_c

        if self._last_energised is None:
            rest_s = float("inf")
        else:
            rest_s = max(0.0, monotonic() - self._last_energised)
        rest_ok = rest_s >= self.min_rest_min * 60.0

        return GateStatus(
            is_cold_by_sensor=cold_by_sensor,
            max_housing_c=round(t_max, 1),
            ambient_c=round(self._latest_ambient, 1),
            margin_c=round(margin, 1),
            rest_seconds=round(rest_s, 1),
            rest_ok=rest_ok,
            operator_confirmed=self._operator_confirmed_off_long,
        )

    def can_start_cold(self) -> tuple[bool, str]:
        """Returns (ok, human-readable reason)."""
        import math
        s = self.status()
        if math.isnan(s.max_housing_c) or math.isnan(s.ambient_c):
            return False, (
                "Cannot decide cold gate — all housing thermocouples read NaN, "
                "or no ambient is known (DHT22 removed, D-155: enter the room "
                "thermometer reading when asked). Check probes then retry."
            )
        if not s.is_cold_by_sensor:
            return False, (
                f"Motor housing {s.max_housing_c} °C is {s.margin_c} °C above ambient "
                f"({s.ambient_c} °C). Wait until margin ≤ {self.cold_margin_c} °C."
            )
        if not s.rest_ok:
            need = self.min_rest_min * 60.0 - s.rest_seconds
            return False, f"Motor must rest {int(need)} s more before cold test."
        if not s.operator_confirmed:
            return False, "Waiting for operator to confirm 'motor has been off a long time'."
        return True, "Cold gate open."

    # ---- resume support
    def force_recheck_after_pause(self) -> None:
        """Clear the operator confirmation so a stale 'yes' can't unlock a
        motor that heated up during a pause."""
        self._operator_confirmed_off_long = False
