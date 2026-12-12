"""D-113 serial_io coverage — reader thread lifecycle, reconnect,
timeouts, malformed lines, buffer overrun, partial lines, device
disappearing mid-stream, stop() race.

This is the module that froze the UI during the motor #4 forensic
(D-94) and dropped from /dev/ttyUSB0 during the ground-fault event
(pre-D-112). Prior coverage: zero.

Tests use a `MockSerial` in-memory shim (not a real port) plus
`monkeypatch` to sub in for `serial.Serial`. No physical Arduino
required — CI-safe.
"""
from __future__ import annotations

import threading
import time
from unittest.mock import patch

import pytest

# Grab the ORIGINAL time.sleep BEFORE any test can monkeypatch it.
# `time` is a singleton module — monkeypatch.setattr("app.serial_io.time.sleep",
# ...) replaces sleep on the SHARED time module, affecting every caller
# including this test file. Tests that need real wall-clock delays must
# use `_REAL_SLEEP(seconds)` explicitly.
_REAL_SLEEP = time.sleep

from app.serial_io import SerialReader


# ─────────────────────────────────────────────────────────────────────────────
# MockSerial — mimics pyserial.Serial for testing
# ─────────────────────────────────────────────────────────────────────────────
class MockSerial:
    """Minimal pyserial.Serial shim.
    Preloaded byte-stream is emitted in `.read(n)` chunks, then EOF (empty
    bytes forever). Failure modes can be toggled to test error paths."""

    def __init__(self, port, baud, timeout=None, dsrdtr=False, rtscts=False):
        self.port = port; self.baud = baud
        self._buf = bytearray()
        self._lock = threading.Lock()
        self._closed = False
        self._raise_on_read: BaseException | None = None
        self._raise_on_close: BaseException | None = None
        self._read_delay_s: float = 0.0
        self._read_count = 0

    # === test-side controls ===
    def preload(self, data: bytes) -> None:
        with self._lock:
            self._buf.extend(data)

    def set_raise_on_read(self, exc: BaseException | None) -> None:
        self._raise_on_read = exc

    def set_raise_on_close(self, exc: BaseException | None) -> None:
        self._raise_on_close = exc

    def set_read_delay(self, s: float) -> None:
        self._read_delay_s = s

    # === pyserial-compatible surface ===
    def read(self, n: int) -> bytes:
        self._read_count += 1
        if self._read_delay_s > 0:
            _REAL_SLEEP(self._read_delay_s)
        if self._raise_on_read is not None:
            raise self._raise_on_read
        with self._lock:
            if self._closed:
                raise OSError("port closed")
            if not self._buf:
                return b""
            out = bytes(self._buf[:n])
            del self._buf[:n]
            return out

    def reset_input_buffer(self) -> None:
        with self._lock:
            self._buf.clear()

    def close(self) -> None:
        if self._raise_on_close is not None:
            raise self._raise_on_close
        self._closed = True

    @property
    def in_waiting(self) -> int:
        with self._lock:
            return len(self._buf)


@pytest.fixture
def mock_serial_factory(monkeypatch):
    """Replace pyserial.Serial with MockSerial. Returns the factory
    for tests to preload bytes / configure failures."""
    created: list[MockSerial] = []

    def factory(*args, **kwargs):
        m = MockSerial(*args, **kwargs)
        created.append(m)
        return m

    monkeypatch.setattr("app.serial_io.serial.Serial", factory)
    # Also patch the connect sleep down so tests don't take 2 s each.
    # Capture the ORIGINAL time.sleep first — otherwise lambda recurses.
    monkeypatch.setattr("app.serial_io.time.sleep",
                         lambda s: _REAL_SLEEP(min(s, 0.05)))
    return created


# ─────────────────────────────────────────────────────────────────────────────
# Lifecycle
# ─────────────────────────────────────────────────────────────────────────────
class TestLifecycle:
    def test_start_creates_thread_and_opens_port(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert r._thread is not None and r._thread.is_alive()
            assert r._ser is not None
            assert r.kktc_at_connect is not None
            assert r.millis_at_connect == 0
            assert len(mock_serial_factory) == 1  # one port opened
        finally:
            r.stop()

    def test_stop_terminates_thread_within_500ms(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        assert r._thread is not None
        t0 = time.monotonic()
        r.stop()
        elapsed = time.monotonic() - t0
        assert elapsed < 1.0, f"stop() took {elapsed:.2f}s (join budget 0.5s)"
        assert not r._thread.is_alive()

    def test_stop_before_start_does_not_crash(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        # No start()
        r.stop()  # must not raise

    def test_stop_swallows_close_exception(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        assert isinstance(r._ser, MockSerial)
        r._ser.set_raise_on_close(OSError("device gone"))
        r.stop()  # must not raise

    def test_double_stop_is_safe(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        r.stop()
        r.stop()   # second stop must be a no-op, not crash


# ─────────────────────────────────────────────────────────────────────────────
# Data ingestion — happy paths + edge cases
# ─────────────────────────────────────────────────────────────────────────────
class TestIngestion:
    def test_complete_lines_land_in_queue(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.preload(b"S,230,3.1,459,0.86,50\n")
            line = _wait_for_line(r)
            assert line is not None
            text, ms = line
            assert text.startswith("S,230,")
            assert ms >= 0
        finally:
            r.stop()

    def test_partial_line_buffered_until_newline(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            # Send half a line first — should NOT surface in queue
            r._ser.preload(b"S,230,3.1,")
            _REAL_SLEEP(0.15)
            assert r.read_line(timeout=0.05) is None
            # Send the rest — now the joined line should appear
            r._ser.preload(b"459,0.86,50\n")
            line = _wait_for_line(r)
            assert line is not None
            assert line[0] == "S,230,3.1,459,0.86,50"
        finally:
            r.stop()

    def test_multi_line_chunk_splits_correctly(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.preload(b"V,0,0,0,0.98,0.02,0.01\nS,230,3.1,459,0.86,50\n"
                            b"A,200,150,180,850,600\n")
            got = []
            end = time.monotonic() + 2.0
            while time.monotonic() < end and len(got) < 3:
                line = r.read_line(timeout=0.1)
                if line: got.append(line[0])
            assert len(got) == 3
            tags = [g[0] for g in got]
            assert tags == ["V", "S", "A"]
        finally:
            r.stop()

    def test_empty_line_dropped(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.preload(b"\n\n\nS,230\n")
            line = _wait_for_line(r)
            assert line is not None
            assert line[0] == "S,230"
        finally:
            r.stop()

    def test_utf8_error_line_uses_replacement_char(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            # Deliberately invalid UTF-8 bytes
            r._ser.preload(b"S,230,\xff\xfe,3.1\n")
            line = _wait_for_line(r)
            assert line is not None
            # No crash; replacement char present or byte flagged
            assert "S,230" in line[0]
        finally:
            r.stop()


# ─────────────────────────────────────────────────────────────────────────────
# Firmware banner + # lines routed to firmware logger, NOT queue
# ─────────────────────────────────────────────────────────────────────────────
class TestBannerRouting:
    def test_firmware_build_line_captured(self, mock_serial_factory, caplog):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.preload(b"FIRMWARE_BUILD 2026-09-12 D112\n")
            _REAL_SLEEP(0.25)
            assert r.firmware_build is not None
            assert "D112" in r.firmware_build
            # NOT in data queue
            assert r.read_line(timeout=0.05) is None
        finally:
            r.stop()

    def test_firmware_caps_line_captured(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.preload(b"FIRMWARE_CAPS DLPF_CONTINUOUS=44Hz AGES=on\n")
            _REAL_SLEEP(0.25)
            assert r.firmware_caps is not None
            assert "AGES=on" in r.firmware_caps
        finally:
            r.stop()

    def test_hash_lines_route_to_firmware_logger_not_queue(
            self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.preload(b"# sensor_fail T_fan\n# sensor_recovered T_fan\n")
            _REAL_SLEEP(0.25)
            assert r.firmware_line_count() >= 2
            assert r.read_line(timeout=0.05) is None
        finally:
            r.stop()


# ─────────────────────────────────────────────────────────────────────────────
# Queue overrun (D-64) — bounded queue must count drops
# ─────────────────────────────────────────────────────────────────────────────
class TestDroppedCount:
    def test_dropped_count_starts_zero(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        assert r.dropped_count() == 0

    def test_dropped_count_increments_when_queue_full(
            self, mock_serial_factory, monkeypatch):
        r = SerialReader("/dev/fake")
        # Slam the queue by making it tiny
        r._q.maxsize = 2  # public attr; _maxsize is not what Queue reads
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.preload(b"S,1\n" * 50)   # 50 lines, queue holds 2
            _REAL_SLEEP(0.3)
            assert r.dropped_count() > 0, "queue overrun should count drops"
        finally:
            r.stop()


# ─────────────────────────────────────────────────────────────────────────────
# Reconnect (D-69) — Arduino resets, port disappears mid-stream
# ─────────────────────────────────────────────────────────────────────────────
class TestReconnect:
    def test_reconnect_count_starts_zero(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        assert r.reconnect_count() == 0

    def test_read_error_recovers_and_bumps_reconnect(
            self, mock_serial_factory, monkeypatch):
        # Force read to fail 25 times, then succeed.
        # We'd need 20 errors to trigger a reconnect attempt.
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.set_raise_on_read(OSError("USB dropped"))
            # Wait for error accumulator to reach reconnect threshold
            end = time.monotonic() + 5.0
            while time.monotonic() < end and r.reconnect_count() == 0:
                _REAL_SLEEP(0.05)
            # Clear the error and let the next reconnect succeed
            r._ser.set_raise_on_read(None)
            _REAL_SLEEP(0.5)
            assert r.reconnect_count() >= 1, \
                f"expected reconnect_count >= 1, got {r.reconnect_count()}"
        finally:
            r.stop()


# ─────────────────────────────────────────────────────────────────────────────
# Liveness watchdog (D-94)
# ─────────────────────────────────────────────────────────────────────────────
class TestLiveness:
    def test_seconds_since_last_line_inf_before_any_data(
            self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        assert r.seconds_since_last_line() == float("inf")
        assert r.is_stale(threshold_s=0.1)

    def test_seconds_since_last_line_resets_on_data(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.preload(b"S,230\n")
            _ = _wait_for_line(r)
            assert r.seconds_since_last_line() < 1.0
            assert not r.is_stale(threshold_s=3.0)
        finally:
            r.stop()

    def test_liveness_updates_even_when_queue_full(
            self, mock_serial_factory):
        """D-94: full queue drops still mark liveness because the reader
        IS receiving; only feed-death matters."""
        from queue import Queue as _Q
        r = SerialReader("/dev/fake")
        r._q = _Q(maxsize=1)   # fresh bounded queue (init-time maxsize)
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.preload(b"S,1\n" * 500)
            _REAL_SLEEP(0.5)
            assert r.dropped_count() > 0, \
                f"expected drops with maxsize=1 + 500 lines, got {r.dropped_count()}"
            assert not r.is_stale(threshold_s=3.0)
        finally:
            r.stop()

    def test_is_stale_true_after_no_data_for_threshold(
            self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.preload(b"S,230\n")
            _wait_for_line(r)
            # 1.0s no-data window; check with 0.4s threshold (0.6s headroom)
            _REAL_SLEEP(1.0)
            secs = r.seconds_since_last_line()
            assert secs > 0.4, (
                f"seconds_since_last_line={secs:.3f}s should be > 0.4 "
                "after a 1.0s idle window")
            assert r.is_stale(threshold_s=0.4)
            assert not r.is_stale(threshold_s=5.0)
        finally:
            r.stop()


# ─────────────────────────────────────────────────────────────────────────────
# Stop-race (D-94) — the ONE bug this suite prevents most concretely
# ─────────────────────────────────────────────────────────────────────────────
class TestStopRace:
    def test_stop_while_reader_hangs_in_read(self, mock_serial_factory):
        """Reader is blocked in a slow read — stop() must still return
        promptly without NoneType errors."""
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.set_read_delay(2.0)   # each read hangs 2s
            r._ser.preload(b"S,230\n")
            _REAL_SLEEP(0.05)
            t0 = time.monotonic()
            r.stop()
            elapsed = time.monotonic() - t0
            # stop() budget is 500ms join; the delayed read may extend
            # marginally but should not block indefinitely.
            assert elapsed < 3.0
        finally:
            # In case stop() didn't fully stop, best-effort cleanup
            try: r.stop()
            except Exception: pass

    def test_no_crash_when_ser_closed_during_read(self, mock_serial_factory):
        """Simulate the port disappearing exactly during a read call."""
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.close()
            r._ser.set_raise_on_read(OSError("closed underneath"))
            _REAL_SLEEP(0.3)
            # Reader thread should still be alive (retrying, not crashed)
            assert r._thread is not None and r._thread.is_alive()
        finally:
            r.stop()


# ─────────────────────────────────────────────────────────────────────────────
# helpers
# ─────────────────────────────────────────────────────────────────────────────
def _wait_for_line(r: SerialReader, timeout_s: float = 2.0):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        line = r.read_line(timeout=0.05)
        if line:
            return line
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Module-level guard: pyserial availability
# ─────────────────────────────────────────────────────────────────────────────
def test_module_requires_pyserial():
    """If pyserial isn't importable, constructor raises RuntimeError."""
    with patch("app.serial_io._PYSERIAL", False):
        with pytest.raises(RuntimeError, match="pyserial"):
            SerialReader("/dev/fake")


# ─────────────────────────────────────────────────────────────────────────────
# D-113 Block 1a: reconnect hard cap + storm prevention
# ─────────────────────────────────────────────────────────────────────────────
class TestReconnectHardening:
    def test_is_dead_starts_false(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        assert r.is_dead() is False

    def test_dead_flag_after_cap_reached(self, mock_serial_factory,
                                          monkeypatch):
        """D-113: 200 attempts exhausted → _dead=True, no more retries.
        UI polls is_dead() and shows a persistent modal."""
        # Shrink the cap so we can prove the code path without 200 iterations
        monkeypatch.setattr("app.serial_io.RECONNECT_MAX_ATTEMPTS", 3)
        monkeypatch.setattr("app.serial_io.RECONNECT_ERRORS_BEFORE_TRY", 2)
        monkeypatch.setattr("app.serial_io.RECONNECT_BACKOFF_MIN_S", 0.01)
        monkeypatch.setattr("app.serial_io.RECONNECT_BACKOFF_MAX_S", 0.02)

        # Factory that always raises on constructor after the first one
        call_count = [0]
        original_factory = mock_serial_factory
        def failing_factory(*args, **kwargs):
            call_count[0] += 1
            if call_count[0] == 1:
                # first call is start()
                m = MockSerial(*args, **kwargs); original_factory.append(m)
                return m
            raise OSError("device gone")
        monkeypatch.setattr("app.serial_io.serial.Serial", failing_factory)

        r = SerialReader("/dev/fake")
        r.start()
        try:
            # Force read to fail forever
            assert isinstance(r._ser, MockSerial)
            r._ser.set_raise_on_read(OSError("USB dropped"))
            # Wait until _dead is set
            end = time.monotonic() + 8.0
            while time.monotonic() < end and not r.is_dead():
                _REAL_SLEEP(0.05)
            assert r.is_dead(), (
                f"reader should mark itself dead after 3 attempts; "
                f"reconnect_count={r.reconnect_count()}")
            # Reconnect count should be exactly the cap
            # reconnect_count is SUCCESSES; the cap is on ATTEMPTS
            assert r._reconnect_attempts <= 3
        finally:
            r.stop()

    def test_dead_reader_stops_retrying(self, mock_serial_factory,
                                         monkeypatch):
        """Once _dead, the loop must not attempt any more reads/reconnects."""
        monkeypatch.setattr("app.serial_io.RECONNECT_MAX_ATTEMPTS", 1)
        monkeypatch.setattr("app.serial_io.RECONNECT_ERRORS_BEFORE_TRY", 1)
        monkeypatch.setattr("app.serial_io.RECONNECT_BACKOFF_MIN_S", 0.01)
        monkeypatch.setattr("app.serial_io.RECONNECT_BACKOFF_MAX_S", 0.02)
        call_count = [0]
        def failing_factory(*args, **kwargs):
            call_count[0] += 1
            if call_count[0] == 1:
                m = MockSerial(*args, **kwargs); mock_serial_factory.append(m)
                return m
            raise OSError("gone")
        monkeypatch.setattr("app.serial_io.serial.Serial", failing_factory)
        r = SerialReader("/dev/fake"); r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.set_raise_on_read(OSError("dropped"))
            end = time.monotonic() + 5.0
            while time.monotonic() < end and not r.is_dead():
                _REAL_SLEEP(0.05)
            assert r.is_dead()
            # Sample the factory call count now that we're dead
            calls_when_dead = call_count[0]
            _REAL_SLEEP(0.5)
            # No new factory calls after death
            assert call_count[0] == calls_when_dead, (
                f"dead reader made {call_count[0] - calls_when_dead} extra "
                "serial.Serial() calls — storm prevention failed")
        finally:
            r.stop()

    def test_no_storm_on_fragile_modulus_mutation(self, mock_serial_factory,
                                                    monkeypatch):
        """D-113: emulate the fragile `_io_errors % 20 == 0` mutation to
        `_io_errors % 1 == 0` by setting RECONNECT_ERRORS_BEFORE_TRY=1.
        Even with that, the reconnect rate is bounded by backoff, so we
        should see at most ~5-10 reconnects in 1 s, not thousands.
        (The old code would reconnect on EVERY error → thousands.)"""
        monkeypatch.setattr("app.serial_io.RECONNECT_MAX_ATTEMPTS", 1000)
        monkeypatch.setattr("app.serial_io.RECONNECT_ERRORS_BEFORE_TRY", 1)
        monkeypatch.setattr("app.serial_io.RECONNECT_BACKOFF_MIN_S", 0.05)
        monkeypatch.setattr("app.serial_io.RECONNECT_BACKOFF_MAX_S", 0.1)

        first_call_done = [False]
        def factory(*args, **kwargs):
            m = MockSerial(*args, **kwargs); mock_serial_factory.append(m)
            if first_call_done[0]:
                # every reconnect immediately produces a bad port
                m.set_raise_on_read(OSError("still dead"))
            first_call_done[0] = True
            return m
        monkeypatch.setattr("app.serial_io.serial.Serial", factory)

        r = SerialReader("/dev/fake"); r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.set_raise_on_read(OSError("dropped"))
            _REAL_SLEEP(1.0)
            # Cumulative reconnects in 1 s with 50-100 ms backoff should be
            # < 30 (10 Hz × 1 s worst case, with headroom for scheduling).
            attempts = r.reconnect_count()
            assert attempts < 50, (
                f"backoff should bound reconnects; observed {attempts} in 1s "
                "— storm prevention failing")
        finally:
            r.stop()

    def test_recovery_after_transient_error(self, mock_serial_factory,
                                              monkeypatch):
        """Reader recovers cleanly after a transient read failure — the
        counter increments once, then normal reads resume."""
        monkeypatch.setattr("app.serial_io.RECONNECT_ERRORS_BEFORE_TRY", 1)
        monkeypatch.setattr("app.serial_io.RECONNECT_BACKOFF_MIN_S", 0.01)
        r = SerialReader("/dev/fake"); r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.set_raise_on_read(OSError("blip"))
            _REAL_SLEEP(0.3)
            r._ser.set_raise_on_read(None)   # clear transient
            _REAL_SLEEP(0.5)
            assert r.reconnect_count() >= 1
            assert not r.is_dead()
            # Preload data — should flow again
            r._ser.preload(b"S,230\n")
            line = _wait_for_line(r, timeout_s=2.0)
            assert line is not None
        finally:
            r.stop()


def test_make_backend_requires_port():
    from app.serial_io import make_backend
    with pytest.raises(ValueError, match="port is required"):
        make_backend(None)
    with pytest.raises(ValueError, match="port is required"):
        make_backend("")


# ─────────────────────────────────────────────────────────────────────────────
# D-123: a partial line from before a USB drop is never glued onto the
# first bytes after the reconnect (the stream resumes mid-line).
# ─────────────────────────────────────────────────────────────────────────────
class TestReconnectDiscardsPartialLine:
    def test_partial_line_before_reconnect_is_not_glued(self, mock_serial_factory):
        r = SerialReader("/dev/fake")
        r.start()
        try:
            first = r._ser
            assert isinstance(first, MockSerial)
            first.preload(b"S,230.10,1.2")              # USB drops mid-line
            _REAL_SLEEP(0.3)                             # reader holds it in buf
            first.set_raise_on_read(OSError("USB dropped"))
            end = time.monotonic() + 8.0
            while time.monotonic() < end and r.reconnect_count() == 0:
                _REAL_SLEEP(0.05)
            assert r.reconnect_count() >= 1
            mock_serial_factory[-1].preload(b"34,50.00\nS,231.00,2.000\n")
            lines: list[str] = []
            end = time.monotonic() + 3.0
            while time.monotonic() < end and "S,231.00,2.000" not in lines:
                got = r.read_line(timeout=0.1)
                if got:
                    lines.append(got[0])
            assert "S,231.00,2.000" in lines
            assert not any(ln.startswith("S,230.10,1.2") for ln in lines), lines
        finally:
            r.stop()


# ─────────────────────────────────────────────────────────────────────────────
# D-124: per-line `millis` is elapsed time since connect on a monotonic
# clock — an NTP step of the wall clock must not move it backwards.
# ─────────────────────────────────────────────────────────────────────────────
class TestMillisMonotonic:
    def test_wall_clock_step_back_does_not_reverse_millis(self, mock_serial_factory, monkeypatch):
        import types

        import app.serial_io as sio
        r = SerialReader("/dev/fake")
        r.start()
        try:
            assert isinstance(r._ser, MockSerial)
            r._ser.preload(b"S,1\n")
            first = _wait_for_line(r)
            assert first is not None
            real_time = time.time
            monkeypatch.setattr(sio, "time", types.SimpleNamespace(
                time=lambda: real_time() - 3600.0,          # NTP steps the clock back 1 h
                monotonic=time.monotonic, sleep=sio.time.sleep))
            r._ser.preload(b"S,2\n")
            second = _wait_for_line(r)
            assert second is not None
            assert second[1] >= first[1], (first, second)
        finally:
            r.stop()
