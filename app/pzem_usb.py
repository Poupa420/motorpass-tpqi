"""D-156: PZEM-004T on its own USB-TTL cable, read by the PC.

Measured on the rig (2026-10-24): through the Mega's Serial1 ~50 % of PZEM
replies were corrupt (dropped bytes / bit errors, independent of poll rate
and of the DHT); through its own USB cable (Prolific PL2303) 0 of 1,622
frames failed. The PZEM therefore moves off the Mega.

One Modbus request (function 0x04, 10 input registers from 0x0000 — the
layout the mandulaj/PZEM-004T-v30 library reads) returns V, I, P, energy,
Hz, PF and the alarm flag from ONE measurement, so the fields are
synchronous with each other (the Mega read one register per request).

Each frame is stamped on the PC monotonic clock (`time.monotonic()`), the
same clock serial_io uses for the Arduino lines (D-124). MainWindow gives
every Arduino S line the newest frame that existed when that S line was
received; its age goes into the A columns. No frame (cable unplugged,
timeouts) → the S row carries NaN with age −1, never a held value.
"""
from __future__ import annotations

import logging
import struct
import threading
import time
from collections import deque
from dataclasses import dataclass
from queue import Empty, Queue
from typing import Any, Optional

_log = logging.getLogger("tpqi.pzem_usb")

PZEM_BAUD = 9600            # PZEM-004T v3 fixed UART rate (Peacefair manual / mandulaj library)
POLL_PERIOD_S = 0.2         # UNSOURCED: one frame per 5 Hz slow tick
REPLY_TIMEOUT_S = 0.15      # library waits 100 ms (PZEM_DEFAULT_READ_TIMEOUT) + margin; rig median 65 ms
STALE_AFTER_S = 3.0         # same budget as PZEM_FRESH_AGE_MS


def crc16(b: bytes) -> int:
    """Modbus RTU CRC-16 (poly 0xA001, init 0xFFFF)."""
    c = 0xFFFF
    for x in b:
        c ^= x
        for _ in range(8):
            c = (c >> 1) ^ 0xA001 if c & 1 else c >> 1
    return c


def request_frame() -> bytes:
    f = bytes([0xF8, 0x04, 0x00, 0x00, 0x00, 0x0A])   # general address, 10 input regs
    c = crc16(f)
    return f + bytes([c & 0xFF, c >> 8])


@dataclass(frozen=True)
class PzemFrame:
    t_mono: float           # PC monotonic s when the reply completed
    V: float
    I: float                # raw PZEM current (calibration applies downstream)
    P: float
    E_wh: int
    HZ: float
    PF: float
    alarm: int
    latency_ms: float


def parse_reply(r: bytes, t_mono: float, latency_ms: float) -> Optional[PzemFrame]:
    """None for any malformed frame: length, address (0xF8 or the unit's own
    0x01, D-119), function, byte count, CRC."""
    if len(r) != 25 or r[0] not in (0xF8, 0x01) or r[1] != 0x04 or r[2] != 20:
        return None
    if crc16(r[:-2]) != (r[-2] | r[-1] << 8):
        return None
    w = struct.unpack(">10H", r[3:23])
    return PzemFrame(t_mono=t_mono, V=w[0] / 10.0, I=(w[1] | w[2] << 16) / 1000.0,
                     P=(w[3] | w[4] << 16) / 10.0, E_wh=w[5] | w[6] << 16,
                     HZ=w[7] / 10.0, PF=w[8] / 100.0, alarm=w[9], latency_ms=latency_ms)


class PzemUsbReader:
    """Background thread polling the PZEM. Thread-safe accessors."""

    def __init__(self, port: str):
        self.port = port
        self._ser: Any = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._hist: deque[PzemFrame] = deque(maxlen=1500)    # D-175: 5 min of frames, so a late drain still matches (was 13 s)
        self.frames: Queue[PzemFrame] = Queue(maxsize=10_000)  # for the black-box log
        self.ok = 0
        self.fail = 0
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        import serial
        self._ser = serial.Serial(self.port, PZEM_BAUD, timeout=REPLY_TIMEOUT_S,
                                  dsrdtr=False, rtscts=False)
        _log.info(f"PZEM USB opened: {self.port} @ {PZEM_BAUD} baud")
        self._thread = threading.Thread(target=self._loop, daemon=True, name="pzem-usb")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
        if self._ser is not None:
            try:
                self._ser.close()
            except Exception:
                _log.exception("PZEM USB close failed")

    def _loop(self) -> None:
        req = request_frame()
        next_t = time.monotonic()
        while not self._stop.is_set():
            try:
                self._ser.reset_input_buffer()
                t0 = time.monotonic()
                self._ser.write(req)
                r = self._ser.read(25)
                t1 = time.monotonic()
                f = parse_reply(r, t1, 1000.0 * (t1 - t0))
            except Exception as e:                      # cable pulled, port error
                f = None
                if self.fail % 50 == 0:
                    _log.warning(f"PZEM USB read error on {self.port}: {e}")
                time.sleep(0.5)
            if f is None:
                self.fail += 1
                if self.fail % 50 == 1:
                    _log.warning(f"PZEM USB: {self.fail} failed frames so far (ok {self.ok})")
            else:
                self.ok += 1
                with self._lock:
                    self._hist.append(f)
                try:
                    self.frames.put_nowait(f)
                except Exception:
                    _log.error("PZEM black-box queue full — frame not logged")
            next_t += POLL_PERIOD_S
            delay = next_t - time.monotonic()
            if delay < 0:                               # fell behind: resync, no burst
                next_t = time.monotonic()
            else:
                self._stop.wait(delay)

    def frame_at(self, t_mono: float) -> Optional[PzemFrame]:
        """Newest frame completed at or before t_mono and not older than
        STALE_AFTER_S — the frame that existed when an S line arrived."""
        with self._lock:
            for f in reversed(self._hist):
                if f.t_mono <= t_mono:
                    return f if t_mono - f.t_mono <= STALE_AFTER_S else None
        return None

    def drain(self) -> list[PzemFrame]:
        out: list[PzemFrame] = []
        while True:
            try:
                out.append(self.frames.get_nowait())
            except Empty:
                return out
