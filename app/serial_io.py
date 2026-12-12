"""pyserial-backed reader with the KKTC time anchor (COWORK §3).

Each queued line carries `millis`: PC-side milliseconds since the port was
opened, on a monotonic clock (D-124) — NOT the Arduino's millis(). With
`kktc_at_connect` it maps any sample back to wall-clock KKTC time; an NTP
step of the wall clock cannot move it backwards.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from queue import Empty, Queue
from typing import Optional

try:
    import serial  # pyserial
    _PYSERIAL = True
except ImportError:
    _PYSERIAL = False

from .config import KKTC_TZ, SERIAL_BAUD, SERIAL_TIMEOUT_S

_log = logging.getLogger("tpqi.serial")

# D-113 (Block 1a): serial hardening constants.
#
# Motor #4's PZEM going dark while the Arduino LEDs stayed lit (D-94) plus
# the 2026-09-16 rig-morning spiral both matched a reconnect-storm pattern
# — the port kept trying to reopen at maximum rate, saturating the CH340.
# We now enforce three separate safeguards:
#
#   RECONNECT_MAX_ATTEMPTS: hard cap on total reconnect tries per session.
#       After this many, the reader marks itself `_dead` and stops
#       retrying. UI polls `is_dead()` and surfaces a persistent modal.
#
#   RECONNECT_ERRORS_BEFORE_TRY: how many consecutive read errors must
#       accumulate before a single reconnect is attempted. The previous
#       `_io_errors % 20 == 0` gate meant that a mutation changing 20 to
#       1 could turn every error into a reconnect (open/close storm).
#       Now we use a monotonic counter — every reconnect INCREMENTS a
#       `_next_reconnect_at_errors` counter so the same modulo mutation
#       cannot induce a storm.
#
#   RECONNECT_BACKOFF_MIN_S / MAX_S: unconditional backoff BEFORE any
#       serial.Serial(...) call. Sleep is always applied, even on the
#       first reconnect. This bounds the fastest possible open-rate at
#       ~2 Hz regardless of what mutations do to the surrounding code.
#
# See DEVIATIONS_LOG.md D-113 for the full narrative and evidence link
# to motor #4 + morning spiral.
RECONNECT_MAX_ATTEMPTS         = 200
RECONNECT_ERRORS_BEFORE_TRY    = 20
RECONNECT_BACKOFF_MIN_S        = 0.5
RECONNECT_BACKOFF_MAX_S        = 5.0


class SerialReader:
    """Non-blocking line reader on a background thread."""

    def __init__(self, port: str, baud: int = SERIAL_BAUD):
        if not _PYSERIAL:
            raise RuntimeError("pyserial not installed — pip install pyserial")
        self.port = port
        self.baud = baud
        self._ser: Optional[serial.Serial] = None
        self._q: Queue[tuple[str, int]] = Queue(maxsize=20_000)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        # D-64 (G-2): count silently-dropped samples so the UI can surface
        # them as a badge. Without this, a full queue drops data invisibly.
        self._dropped_count: int = 0
        # D-58 (G-1): count firmware # lines routed to tpqi.firmware.
        self._firmware_line_count: int = 0
        # D-69 (G-8): reconnection state — count port re-opens after failure.
        self._reconnect_count: int = 0
        # D-94 (motor #4 forensic): monotonic timestamp of last VALID data
        # line (S/V/W tag) received from the Arduino. Used by the UI
        # watchdog to detect a stalled feed even when the reader thread
        # is technically still running.
        self._last_line_at: float = 0.0
        # D-100 flash-verification: parse FIRMWARE_BUILD / FIRMWARE_CAPS
        # from the boot banner so the app can warn if the flashed sketch
        # predates the D-100 DLPF fix. None until banner arrives.
        self.firmware_build: Optional[str] = None
        self.firmware_caps: Optional[str] = None

        # D-113 (Block 1a): dead-flag + reconnect budget. Once _dead is
        # True the reader thread has given up permanently — no more
        # reconnect attempts. UI polls is_dead() and surfaces a modal.
        self._dead: bool = False
        # Monotonic gate — each reconnect INCREMENTS the threshold so a
        # single mutation of `_io_errors % N` cannot induce a storm.
        self._next_reconnect_at_errors: int = RECONNECT_ERRORS_BEFORE_TRY
        # D-113: total attempts (successful + failed). The cap fires on
        # THIS counter, not _reconnect_count (which only bumps on
        # success). A port that's genuinely dead → every attempt fails
        # → _reconnect_count stays 0 → without a separate counter the
        # cap would never fire.
        self._reconnect_attempts: int = 0

        # KKTC anchor
        self.kktc_at_connect: Optional[datetime] = None
        self.millis_at_connect: Optional[int] = None
        self._t0 = 0.0

    def start(self) -> None:
        self._ser = serial.Serial(self.port, self.baud, timeout=SERIAL_TIMEOUT_S,
                                  dsrdtr=False, rtscts=False)
        _log.info(f"Serial port opened: {self.port} @ {self.baud} baud")
        # Arduino auto-reset on open — wait a moment
        time.sleep(1.8)
        self._ser.reset_input_buffer()
        self.kktc_at_connect = datetime.now(KKTC_TZ)
        self._t0 = time.monotonic()           # D-124: elapsed, never wall clock
        self.millis_at_connect = 0
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="serial-rx")
        self._thread.start()
        _log.info(f"Serial RX thread started (KKTC anchor: {self.kktc_at_connect.isoformat()})")

    def stop(self) -> None:
        # D-94: signal FIRST so the reader loop can exit its retry branch
        # cleanly instead of racing with a partially-closed handle. Wait a
        # short moment for the thread to notice before actually closing
        # the pyserial handle — this prevents the "NoneType object cannot be
        # interpreted as an integer" exception that flooded 2026-08-30 logs.
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=0.5)
        if self._ser:
            try:
                self._ser.close()
                _log.info(f"Serial port closed: {self.port}")
            except Exception as e:
                _log.warning(f"Serial close error on {self.port}: {e}")

    def read_line(self, timeout: float = 0.05) -> Optional[tuple[str, int]]:
        try:
            return self._q.get(timeout=timeout)
        except Empty:
            return None

    # D-64 (G-2): dropped-sample counter for UI badge. Non-zero = the app
    # is not keeping up with the serial stream.
    def dropped_count(self) -> int:
        return self._dropped_count

    # D-58 (G-1): firmware # line counter (informational).
    def firmware_line_count(self) -> int:
        return self._firmware_line_count

    # D-69 (G-8): reconnect counter (informational; non-zero → port
    # was reopened at least once, expected if Arduino resets mid-test).
    def reconnect_count(self) -> int:
        return self._reconnect_count

    # D-94 (motor #4 forensic): expose stream staleness so the UI can badge
    # sensor tiles and a watchdog can raise a visible alert.
    def seconds_since_last_line(self) -> float:
        if self._last_line_at == 0.0:
            return float("inf")
        return time.monotonic() - self._last_line_at

    def is_stale(self, threshold_s: float = 3.0) -> bool:
        return self.seconds_since_last_line() > threshold_s

    # D-113 (Block 1a): the UI polls this to decide whether to surface
    # a persistent "SERIAL DEAD — reconnect the Arduino" modal. A
    # dead reader will NEVER emit another line; there is no recovery
    # path from user's perspective except restart the app.
    def is_dead(self) -> bool:
        return self._dead

    def _loop(self) -> None:
        buf = b""
        _io_errors = 0
        while not self._stop.is_set():
            # D-113 (Block 1a): dead-flag short-circuit. Once dead we
            # still honour stop() but do NOT attempt any I/O.
            if self._dead:
                time.sleep(0.1)
                continue
            try:
                chunk = self._ser.read(256)  # type: ignore[union-attr]
                _io_errors = 0
            except Exception as e:
                # D-123: the rest of any partial line in buf will never arrive
                # (the port is reset on reconnect and resumes mid-line); keep
                # it and it is glued onto the next fragment as one fake line.
                buf = b""
                _io_errors += 1
                if _io_errors == 1 or _io_errors % 20 == 0:
                    _log.warning(f"Serial read error ({self.port}): {e}")
                # D-113 (Block 1a): monotonic reconnect gate. Old code
                # used `_io_errors % 20 == 0`, which meant a single
                # mutation of the modulus could turn every error into
                # a reconnect attempt (open/close storm). Now we track
                # `_next_reconnect_at_errors` — a threshold that
                # INCREMENTS after every attempt, so the same modulo
                # bug bomb cannot induce a storm.
                if _io_errors >= self._next_reconnect_at_errors:
                    self._next_reconnect_at_errors = (
                        _io_errors + RECONNECT_ERRORS_BEFORE_TRY
                    )
                    # D-113 hard cap. After RECONNECT_MAX_ATTEMPTS,
                    # give up permanently. UI polls is_dead() and
                    # shows a persistent modal.
                    if self._reconnect_attempts >= RECONNECT_MAX_ATTEMPTS:
                        _log.error(
                            f"Serial reader DEAD ({self.port}) — "
                            f"exhausted {RECONNECT_MAX_ATTEMPTS} reconnect "
                            "attempts. Restart the app.")
                        self._dead = True
                        continue
                    self._reconnect_attempts += 1
                    # D-113: UNCONDITIONAL backoff before every reopen,
                    # even the first. Bounds open-rate at ~2 Hz worst
                    # case regardless of mutations elsewhere.
                    backoff = min(
                        RECONNECT_BACKOFF_MIN_S
                        * (2 ** min(self._reconnect_attempts - 1, 4)),
                        RECONNECT_BACKOFF_MAX_S,
                    )
                    _log.warning(
                        f"Serial reconnect attempt "
                        f"{self._reconnect_attempts}/{RECONNECT_MAX_ATTEMPTS} "
                        f"on {self.port} — backoff {backoff:.2f}s "
                        f"(errors since last success: {_io_errors})")
                    try:
                        try: self._ser.close()  # type: ignore[union-attr]
                        except Exception: pass
                        time.sleep(backoff)
                        self._ser = serial.Serial(
                            self.port, self.baud, timeout=SERIAL_TIMEOUT_S,
                            dsrdtr=False, rtscts=False)
                        time.sleep(1.8)   # Arduino auto-reset settle
                        self._ser.reset_input_buffer()
                        self._reconnect_count += 1
                        _log.info(f"Serial reconnected ({self.port}), "
                                  f"attempt {self._reconnect_attempts} "
                                  f"succeeded (successes {self._reconnect_count})")
                        _io_errors = 0
                        self._next_reconnect_at_errors = (
                            RECONNECT_ERRORS_BEFORE_TRY
                        )
                    except Exception as re:
                        _log.warning(
                            f"Reconnect attempt {self._reconnect_attempts} "
                            f"failed: {re}")
                time.sleep(0.05); continue
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                line_bytes, _, buf = buf.partition(b"\n")
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                millis = int((time.monotonic() - self._t0) * 1000)
                # D-100: firmware banner build-id parsing (before the
                # # prefix check because these are non-# banner lines).
                if line.startswith("FIRMWARE_BUILD"):
                    self.firmware_build = line
                    logging.getLogger("tpqi.firmware").info(line)
                    continue
                if line.startswith("FIRMWARE_CAPS"):
                    self.firmware_caps = line
                    logging.getLogger("tpqi.firmware").info(line)
                    continue
                # D-58 (G-1): firmware diagnostic lines route to a dedicated
                # logger instead of the data queue. Downstream validator does
                # not need to see them.
                if line.startswith("#"):
                    logging.getLogger("tpqi.firmware").info(
                        f"{millis}ms  {line}")
                    self._firmware_line_count += 1
                    continue
                try:
                    self._q.put_nowait((line, millis))
                    # D-94: mark liveness only when a data line lands in the
                    # queue. Full-queue drops still count as liveness because
                    # the reader IS still receiving; only feed-death matters.
                    self._last_line_at = time.monotonic()
                except Exception:
                    # D-64 (G-2): count drops (queue full) so UI can badge.
                    self._dropped_count += 1
                    self._last_line_at = time.monotonic()


def make_backend(port: Optional[str]):
    """Factory. Returns a serial reader for the Arduino."""
    if not port:
        raise ValueError("port is required")
    b = SerialReader(port); b.start(); return b
