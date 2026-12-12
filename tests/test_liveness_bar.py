"""D-113 Block 2: LivenessStatusBar unit tests. Bench-critical UI — a
frozen tile must never look identical to a live one.

D-113 Item 3 diagnosis note: the earlier `-v` hang was pytest-timeout=30s
firing under verbose-report overhead on tests that sleep 3-4 s of real
wall-clock. Not a Qt deadlock. Fix: shrink SLOW_MS in the test bar to
0.5s + tighter sleeps."""
from __future__ import annotations

import time

import pytest
from PyQt6.QtWidgets import QApplication

from app.ui.liveness_bar import LivenessStatusBar, _COLOUR_DEAD, \
    _COLOUR_FRESH, _COLOUR_NEVER, _COLOUR_SLOW, _COLOUR_STALE
from app.validator import AgeSample, SlowSample


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def bar(qapp):
    b = LivenessStatusBar()
    yield b
    b._t.stop()


def _mk_slow(TAMB=25.0) -> SlowSample:
    return SlowSample(V=230.0, I_pzem=3.15, P=459.0, PF=0.86, HZ=50.0,
                       T_fan=55.0, T_shaft=42.0, T_cable=38.0, TAMB=TAMB,
                       raw_line="")


class TestInitialState:
    def test_all_badges_grey_before_data(self, bar):
        bar._tick()
        # Every badge starts "never" / "wait" / grey
        for badge, expected_text in (
            (bar._b_serial, "(no port)"),
            (bar._b_v,      "never"),
            (bar._b_pf,     "never"),
            (bar._b_tf,     "wait"),
            (bar._b_ta,     "wait"),
            (bar._b_mpu,    "wait"),
        ):
            assert badge._value_lbl.text() == expected_text
            assert badge._last_colour == _COLOUR_NEVER


class TestFreshData:
    def test_pzem_ages_render_green_when_recent(self, bar):
        bar.set_last_age(AgeSample(200, 150, 180, 850, 600, raw_line=""))
        bar._tick()
        # All 5 PZEM badges should be fresh (green)
        for badge in (bar._b_v, bar._b_i, bar._b_p, bar._b_hz):
            assert badge._last_colour == _COLOUR_FRESH, (
                f"badge should be FRESH, is {badge._last_colour}")
        # PF at 850 ms is under FRESH_MS (1000 ms) so still green
        assert bar._b_pf._last_colour == _COLOUR_FRESH

    def test_thermocouple_tiles_green_immediately_after_slow(self, bar):
        bar.set_last_slow(_mk_slow())
        bar._tick()
        for badge in (bar._b_tf, bar._b_ts, bar._b_tc, bar._b_ta):
            assert badge._last_colour == _COLOUR_FRESH

    def test_tamb_nan_renders_as_never(self, bar):
        bar.set_last_slow(_mk_slow(TAMB=float("nan")))
        bar._tick()
        assert bar._b_ta._value_lbl.text() == "NaN"
        assert bar._b_ta._last_colour == _COLOUR_NEVER


class TestStaleTransition:
    def test_pzem_age_line_goes_stale_over_time(self, bar):
        """Feed a PF age of 700 ms; wait 2.4 s; total > 3 s → STALE."""
        bar.set_last_age(AgeSample(200, 150, 180, 700, 600, raw_line=""))
        time.sleep(2.4)
        bar._tick()
        # 700 + ~2400 = ~3100 ms → over SLOW_MS (3000) → red
        assert bar._b_pf._last_colour == _COLOUR_STALE, (
            f"PF should be STALE after 2.4s idle, "
            f"got {bar._b_pf._last_colour}")

    def test_thermocouple_tiles_stale_after_no_slow(self, bar):
        bar.set_last_slow(_mk_slow())
        time.sleep(3.2)
        bar._tick()
        assert bar._b_tf._last_colour == _COLOUR_STALE


class TestSerialStateGate:
    def test_serial_badge_dead_when_backend_reports_dead(self, bar):
        class _MockDead:
            def is_dead(self): return True
            def seconds_since_last_line(self): return float("inf")
            def reconnect_count(self): return 0
            _reconnect_attempts = 0
        bar.set_backend(_MockDead())
        bar._tick()
        assert bar._b_serial._last_colour == _COLOUR_DEAD
        assert "DEAD" in bar._b_serial._value_lbl.text()

    def test_serial_badge_live_when_backend_recent(self, bar):
        class _MockLive:
            def is_dead(self): return False
            def seconds_since_last_line(self): return 0.15
            def reconnect_count(self): return 0
            _reconnect_attempts = 0
        bar.set_backend(_MockLive())
        bar._tick()
        assert bar._b_serial._last_colour == _COLOUR_FRESH
        assert "live" in bar._b_serial._value_lbl.text()

    def test_reconnect_badge_flags_non_zero_attempts(self, bar):
        class _MockRecovering:
            def is_dead(self): return False
            def seconds_since_last_line(self): return 0.1
            def reconnect_count(self): return 2
            _reconnect_attempts = 5   # 3 attempts failed
        bar.set_backend(_MockRecovering())
        bar._tick()
        assert bar._b_reconn._last_colour == _COLOUR_STALE
        assert "2/5" in bar._b_reconn._value_lbl.text()


class TestDecoupledFromDataIngest:
    def test_bar_ages_even_when_data_stops(self, bar):
        """D-113: bar must keep re-painting from wall-clock even when
        no new samples arrive. A frozen tile must not look identical to
        a live one just because the callback stopped firing."""
        bar.set_last_slow(_mk_slow())
        bar._tick()
        c_before = bar._b_tf._last_colour
        time.sleep(3.5)
        bar._tick()   # no new set_last_slow — but colour must still change
        c_after = bar._b_tf._last_colour
        assert c_before == _COLOUR_FRESH
        assert c_after  == _COLOUR_STALE
        assert c_before != c_after
