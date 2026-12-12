"""Very small command channel to the firmware for the SSR.

Firmware protocol:
    M1  → SSR-25DA ON  (motor mains connected)
    M0  → SSR-25DA OFF (motor mains disconnected)

Each command is a single ASCII line ending in '\\n'. The firmware writes
`# ACK <cmd>` or `# NAK <cmd>` back on the same serial stream — the serial
reader treats those lines as comments and skips them.

INA226 R1/R0 test-circuit relay commands removed per D-78 (D-77 destroyed
the INA226 hardware; the discharge physics is unsafe for cap-run motors).
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Optional


class RelayBus:
    """Wraps the serial backend. Safe-fails if the port is not yet open.

    D-125: a command reports whether it was written; `motor_on` changes only
    on a delivered command. An M0 that could not be written (port closed —
    e.g. the reader's reconnect window) stays `off_pending` and is re-sent by
    `retry_pending()` until delivered; `on_off_pending_change(bool)` lets the
    UI alert the operator on each transition."""

    def __init__(self, backend):
        self.backend = backend
        self._log = logging.getLogger("tpqi.relay")
        self.motor_on: bool = False
        self.off_pending: bool = False
        self.on_off_pending_change: Optional[Callable[[bool], None]] = None
        # D-209: every M1 asks the interlock first (latched safety trip, or no
        # nameplate I_N to arm the current trip). Non-empty string = refused.
        self.interlock: Optional[Callable[[], Optional[str]]] = None
        self.energised_at: Optional[float] = None    # monotonic time of the delivered M1
        self.refused_reason: Optional[str] = None

    HEARTBEAT_PERIOD_S = 1.0     # D-147: firmware watchdog trips after 5 s of silence

    def heartbeat(self) -> None:
        """D-147 (P1): feed the firmware host-silence watchdog. Called from the
        GUI-thread serial pump every tick; sends "H" at most once a second."""
        now = time.monotonic()
        if now - getattr(self, "_last_beat", -1e9) >= self.HEARTBEAT_PERIOD_S:
            if self._write("H", log=False):
                self._last_beat = now

    def _write(self, cmd: str, log: bool = True) -> bool:
        ser = getattr(self.backend, "_ser", None)
        if ser is None or not getattr(ser, "is_open", False):
            return False
        try:
            ser.write((cmd + "\n").encode("ascii"))
            ser.flush()
            if log:
                self._log.info(f"→ {cmd}")
            return True
        except Exception as e:
            self._log.warning(f"relay write failed ({cmd}): {e}")
            return False

    def _set_off_pending(self, pending: bool) -> None:
        if pending == self.off_pending:
            return
        self.off_pending = pending
        if pending:
            self._log.critical("M0 NOT DELIVERED — SSR may still be ON; retrying until the port is back")
        else:
            self._log.warning("pending M0 delivered — SSR commanded OFF")
        if self.on_off_pending_change:
            self.on_off_pending_change(pending)

    # ---- Motor mains
    def motor_energise(self) -> bool:
        why = self.interlock() if self.interlock else None
        self.refused_reason = why
        if why:
            self._log.critical(f"M1 REFUSED by interlock: {why}")
            return False
        ok = self._write("M1")
        if ok:
            self.motor_on = True
            self.energised_at = time.monotonic()
            self._set_off_pending(False)        # a delivered M1 supersedes an old pending M0
        else:
            self._log.warning("relay cmd NOT SENT (port not open): M1")
        return ok

    def motor_deenergise(self) -> bool:
        ok = self._write("M0")
        if ok:
            self.motor_on = False
            self.energised_at = None
        self._set_off_pending(not ok)
        return ok

    def retry_pending(self) -> bool:
        """Re-send an undelivered M0. Cheap when nothing is pending — the
        serial pump calls it every tick. True when nothing is pending."""
        return self.motor_deenergise() if self.off_pending else True

    # ---- D-89 (PART C5) — 250 Hz burst trigger
    def start_burst(self) -> None:
        """Fire the T1 command → firmware runs a 2 s / 250 Hz vibration burst.
        Firmware ACKs with `# ACK T1` + `# burst_start <ms>ms 250Hz vib DLPF=94Hz`
        and streams `B,t_ms,ax,ay,az` lines until it emits `# burst_end DLPF=44Hz`.
        The serial reader routes `#` lines to logger; `B` lines to the burst
        collector on the UI side."""
        self._write("T1")

    # ---- Safety-critical shutdown
    def all_off(self) -> bool:
        """Called on E-STOP / app close / crash-hook. Never let a motor stay
        energised because the software died. False = NOT delivered (pending)."""
        return self.motor_deenergise()
