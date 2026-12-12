"""D-113 Block 2: LivenessStatusBar — persistent per-field age display.

Design driver: at the workshop bench the operator MUST see whether a
sensor is live or frozen at a glance. Motor #4's PZEM going dark while
the app kept showing plausible values (last-good-hold) cost 40 % of
that session's captures. The reader-thread liveness watchdog (D-94)
detects a fully-dead feed; this bar surfaces per-field staleness
BEFORE the whole feed dies, so operators catch a single register
freeze.

Layout (horizontal, bottom of MainWindow):

    [SERIAL: live 120ms] [V ● 0.2s] [I ● 0.2s] [P ● 0.2s]
    [PF ● 12s STALE]  [HZ ● 0.5s] [Tfan ● 0s] [Tshaft ● 0s]
    [Tcable ● 0s] [TAMB ● NaN]  [MPU ● 0s]  [reconnects: 0]

Each badge:
  green   fresh   (< FRESH_MS)
  amber   slow    (FRESH_MS ≤ age < SLOW_MS)
  red     STALE   (≥ SLOW_MS)
  grey    never   (never read since boot / NaN / age = -1 firmware sentinel)

The SERIAL badge is the WHOLE-FEED liveness: "live NNN ms" green,
"STALE" red, "DEAD" red bold (reader gave up per D-113 Block 1a).

The bar refreshes at 5 Hz via QTimer, DECOUPLED from data ticks so it
keeps updating even when data has completely stopped (age keeps
growing → tile turns red).
"""
from __future__ import annotations

import math
from typing import Optional

from PyQt6.QtCore import QTimer, QTime
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget


_COLOUR_FRESH  = "#4caf50"
_COLOUR_SLOW   = "#ffb300"
_COLOUR_STALE  = "#f44336"
_COLOUR_NEVER  = "#666666"
_COLOUR_DEAD   = "#ff2020"


class _Badge(QFrame):
    """One compact tile: name + coloured dot + short age text."""

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(
            "QFrame { background: #1a1a1a; border-radius: 3px;"
            "  padding: 2px 6px; margin: 0 2px; }")
        self.setMinimumHeight(24)
        lay = QHBoxLayout(self); lay.setContentsMargins(4, 1, 4, 1)
        lay.setSpacing(4)
        self._name_lbl = QLabel(name)
        self._name_lbl.setStyleSheet("color:#aaa;font-size:10px;")
        self._value_lbl = QLabel("—")
        self._value_lbl.setStyleSheet(
            f"color:{_COLOUR_NEVER};font-size:10px;font-weight:600;"
            "font-family:'Consolas','Menlo',monospace;")
        lay.addWidget(self._name_lbl)
        lay.addWidget(self._value_lbl)
        self._last_colour = _COLOUR_NEVER

    def set(self, text: str, colour: str) -> None:
        self._value_lbl.setText(text)
        if colour != self._last_colour:
            self._last_colour = colour
            self._value_lbl.setStyleSheet(
                f"color:{colour};font-size:10px;font-weight:600;"
                "font-family:'Consolas','Menlo',monospace;")


class LivenessStatusBar(QWidget):
    """Persistent liveness status bar. Attach to MainWindow.

    Wiring (per D-113 Block 2):
        - `set_backend(serial_reader)` — the reader instance to poll
        - `set_last_slow(SlowSample)` — call from main._drain_serial when
          an S line has been processed. Bar reads T_fan/T_shaft/T_cable/
          TAMB freshness from the sample.
        - `set_last_age(AgeSample)` — call from main._drain_serial when
          an A line arrives. Bar reads V/I/P/PF/HZ per-field ages.
        - `set_last_vib_millis(int)` — call from main._drain_serial when
          a V line arrives.
        - `_tick()` — internal QTimer, 200 ms cadence; recomputes ages
          against wall-clock even when data has stopped arriving.
    """

    FRESH_MS = 1000
    SLOW_MS  = 3000

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet("QWidget { background: #0f0f0f; }")
        self.setFixedHeight(30)
        lay = QHBoxLayout(self); lay.setContentsMargins(6, 2, 6, 2)
        lay.setSpacing(2)

        # SERIAL first — its state is the master gate
        self._b_serial = _Badge("SERIAL")
        lay.addWidget(self._b_serial)

        # D-112 PZEM per-field ages
        self._b_v   = _Badge("V")
        self._b_i   = _Badge("I")
        self._b_p   = _Badge("P")
        self._b_pf  = _Badge("PF")
        self._b_hz  = _Badge("HZ")
        for b in (self._b_v, self._b_i, self._b_p, self._b_pf, self._b_hz):
            lay.addWidget(b)

        # Thermocouples + DHT — freshness = time since last S line
        self._b_tf  = _Badge("Tfan")
        self._b_ts  = _Badge("Tshaft")
        self._b_tc  = _Badge("Tcable")
        self._b_ta  = _Badge("TAMB")
        for b in (self._b_tf, self._b_ts, self._b_tc, self._b_ta):
            lay.addWidget(b)

        # MPU freshness = time since last V line
        self._b_mpu = _Badge("MPU")
        lay.addWidget(self._b_mpu)

        # Reconnect counter (D-113 Block 1a): non-zero = something
        # was going wrong that recovered. Zero = clean session.
        self._b_reconn = _Badge("rcxn")
        lay.addWidget(self._b_reconn)

        lay.addStretch(1)

        # State
        self._backend = None                        # SerialReader | None
        self._last_slow_wall_ms: Optional[int] = None
        self._last_age_wall_ms: Optional[int] = None
        self._last_vib_wall_ms: Optional[int] = None
        self._last_slow_tamb_nan = True   # DHT22 default until proven live
        self._last_v_age_ms  = -1
        self._last_i_age_ms  = -1
        self._last_p_age_ms  = -1
        self._last_pf_age_ms = -1
        self._last_hz_age_ms = -1

        # Refresh at 5 Hz — DECOUPLED from data ingest. Keeps updating
        # even when the whole serial stream has gone silent (tile
        # deteriorates to STALE).
        self._t = QTimer(self)
        self._t.setInterval(200)
        self._t.timeout.connect(self._tick)
        self._t.start()

    # ── public wiring ───────────────────────────────────────────────
    def set_backend(self, backend) -> None:
        self._backend = backend

    def set_last_slow(self, s) -> None:
        """Called from main._drain_serial when an S line has been
        processed. Records wall-clock timestamp; the timer then ages
        it against the real time on every 200 ms tick."""
        self._last_slow_wall_ms = QTime.currentTime().msecsSinceStartOfDay()
        self._last_slow_tamb_nan = (
            s.TAMB is None or (isinstance(s.TAMB, float) and math.isnan(s.TAMB))
        )

    def set_last_age(self, a) -> None:
        """Called when an A line arrives. Records the per-field ages
        the firmware emitted PLUS the wall-clock so we can add the
        elapsed since that A."""
        self._last_age_wall_ms = QTime.currentTime().msecsSinceStartOfDay()
        self._last_v_age_ms  = a.v_age_ms
        self._last_i_age_ms  = a.i_age_ms
        self._last_p_age_ms  = a.p_age_ms
        self._last_pf_age_ms = a.pf_age_ms
        self._last_hz_age_ms = a.hz_age_ms

    def set_last_vib_millis(self, _millis: int) -> None:
        self._last_vib_wall_ms = QTime.currentTime().msecsSinceStartOfDay()

    # ── rendering ────────────────────────────────────────────────────
    def _tick(self) -> None:
        now_ms = QTime.currentTime().msecsSinceStartOfDay()
        # SERIAL — whole-feed state
        if self._backend is None:
            self._b_serial.set("(no port)", _COLOUR_NEVER)
        else:
            b = self._backend
            if getattr(b, "is_dead", lambda: False)():
                self._b_serial.set("DEAD", _COLOUR_DEAD)
            else:
                sec = getattr(b, "seconds_since_last_line",
                              lambda: float("inf"))()
                if sec == float("inf"):
                    self._b_serial.set("wait", _COLOUR_NEVER)
                elif sec < 1.0:
                    self._b_serial.set(f"live {sec*1000:.0f}ms",
                                        _COLOUR_FRESH)
                elif sec < 3.0:
                    self._b_serial.set(f"slow {sec:.1f}s",
                                        _COLOUR_SLOW)
                else:
                    self._b_serial.set(f"STALE {sec:.1f}s",
                                        _COLOUR_STALE)
            # Reconnect count badge
            rc = getattr(b, "reconnect_count", lambda: 0)()
            att = getattr(b, "_reconnect_attempts", 0)
            if att == 0:
                self._b_reconn.set("0", _COLOUR_FRESH)
            elif rc == att:
                # Every attempt succeeded (rare but valid — port blipped)
                self._b_reconn.set(f"{rc}", _COLOUR_SLOW)
            else:
                self._b_reconn.set(f"{rc}/{att}", _COLOUR_STALE)

        # D-112 PZEM per-field: firmware-reported age PLUS elapsed since
        # the A line arrived (bar updates even when data stops).
        elapsed_since_age = (
            (now_ms - self._last_age_wall_ms) if self._last_age_wall_ms is not None
            else None
        )
        for badge, age_ms in (
            (self._b_v,  self._last_v_age_ms),
            (self._b_i,  self._last_i_age_ms),
            (self._b_p,  self._last_p_age_ms),
            (self._b_pf, self._last_pf_age_ms),
            (self._b_hz, self._last_hz_age_ms),
        ):
            if age_ms is None or age_ms < 0 or self._last_age_wall_ms is None:
                badge.set("never", _COLOUR_NEVER)
                continue
            total = age_ms + (elapsed_since_age or 0)
            self._paint_age(badge, total)

        # Thermocouples + TAMB — freshness = time since last S line
        if self._last_slow_wall_ms is None:
            for badge in (self._b_tf, self._b_ts, self._b_tc, self._b_ta):
                badge.set("wait", _COLOUR_NEVER)
        else:
            elapsed = now_ms - self._last_slow_wall_ms
            for badge in (self._b_tf, self._b_ts, self._b_tc):
                self._paint_age(badge, elapsed)
            if self._last_slow_tamb_nan:
                self._b_ta.set("NaN", _COLOUR_NEVER)
            else:
                self._paint_age(self._b_ta, elapsed)

        # MPU — freshness = time since last V line
        if self._last_vib_wall_ms is None:
            self._b_mpu.set("wait", _COLOUR_NEVER)
        else:
            elapsed = now_ms - self._last_vib_wall_ms
            self._paint_age(self._b_mpu, elapsed)

    def _paint_age(self, badge: _Badge, age_ms: int) -> None:
        if age_ms < self.FRESH_MS:
            badge.set(f"{age_ms/1000:.1f}s", _COLOUR_FRESH)
        elif age_ms < self.SLOW_MS:
            badge.set(f"{age_ms/1000:.1f}s", _COLOUR_SLOW)
        else:
            badge.set(f"STALE {age_ms/1000:.0f}s", _COLOUR_STALE)
