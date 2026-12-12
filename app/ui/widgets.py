"""Reusable Qt widgets — TPQI gauge, sensor tile, stopwatch, checklist row."""

from __future__ import annotations

from time import monotonic

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


# ─────────────────────────────────────────────────────────────────────────────
# TPQI colour gauge
# ─────────────────────────────────────────────────────────────────────────────
class TpqiGauge(QWidget):
    """Big semicircular gauge coloured by band. Read-only."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._value: float | None = None
        self._band = "—"
        self.setMinimumSize(220, 140)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, tpqi: float | None, band: str = "—") -> None:
        self._value = tpqi
        self._band = band
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.rect().adjusted(10, 10, -10, -10)
        # background arc
        p.setPen(QPen(QColor(60, 60, 60), 14))
        p.drawArc(r, 0, 180 * 16)
        # coloured arc
        if self._value is not None:
            angle = int(180 * (max(0, min(100, self._value)) / 100.0))
            colour = self._band_colour(self._band)
            p.setPen(QPen(colour, 14))
            p.drawArc(r, 180 * 16, -angle * 16)
        # centre text
        p.setPen(QColor(230, 230, 230))
        f = QFont(); f.setPointSize(28); f.setBold(True)
        p.setFont(f)
        txt = f"{self._value:.0f}" if self._value is not None else "—"
        p.drawText(r.adjusted(0, 10, 0, 0), Qt.AlignmentFlag.AlignCenter, txt)
        f2 = QFont(); f2.setPointSize(11)
        p.setFont(f2)
        p.drawText(r.adjusted(0, 55, 0, 0),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom,
                   f"TPQI · {self._band}")

    @staticmethod
    def _band_colour(band: str) -> QColor:
        return {
            "LOW":  QColor(217,  83,  79),
            "MED":  QColor(240, 173,  78),
            "HIGH": QColor( 92, 184,  92),
        }.get(band, QColor(140, 140, 140))


# ─────────────────────────────────────────────────────────────────────────────
# Sensor tile — value + plain-language note
# ─────────────────────────────────────────────────────────────────────────────
class SensorTile(QFrame):
    """Fixed-geometry sensor tile — the value uses a monospace font so digits
    are the same width no matter what number is displayed, and the stylesheet
    is only rewritten when the colour actually changes. Prevents the
    "vibrating screen" effect at 5-100 Hz update rates."""

    # D-112 staleness badge colours (age → colour):
    #   fresh (< FRESH_MS)  → green
    #   slow  (< SLOW_MS)   → amber
    #   stale (>= SLOW_MS)  → red, tile background dimmed
    #   never (-1)          → grey, tile background dimmed
    FRESH_MS = 1000
    SLOW_MS  = 3000
    _AGE_FRESH  = "#4caf50"
    _AGE_SLOW   = "#ffb300"
    _AGE_STALE  = "#f44336"
    _AGE_NEVER  = "#666666"
    _BG_LIVE    = "#1c1c1c"
    _BG_DIMMED  = "#2a1010"        # subtle red-tinged dark for stale/never

    def __init__(self, label: str, unit: str = "", parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._frame_style_live = (
            "QFrame { border: 1px solid #333; border-radius: 6px; padding: 6px;"
            f"  background: {self._BG_LIVE}; }}"
        )
        self._frame_style_dim = (
            "QFrame { border: 1px solid #663333; border-radius: 6px; padding: 6px;"
            f"  background: {self._BG_DIMMED}; }}"
        )
        self.setStyleSheet(self._frame_style_live)
        self._last_frame_dim = False
        # Fixed size — Qt cannot re-lay out on every setText.
        self.setMinimumHeight(114)     # +18 for age line (D-112)
        self.setMinimumWidth(120)

        self._label = label; self._unit = unit
        self._last_colour = "#eee"        # cached — see set() below
        self._last_age_colour = self._AGE_NEVER  # cached age dot colour

        v = QVBoxLayout(self); v.setContentsMargins(8, 4, 8, 4); v.setSpacing(0)

        self._name = QLabel(label)
        self._name.setStyleSheet("color:#aaa;font-size:11px;")

        self._value = QLabel("—")
        self._value.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._value.setStyleSheet(
            "color:#eee;font-size:22px;font-weight:700;"
            "font-family:'Consolas','Menlo','DejaVu Sans Mono',monospace;")
        # Fixed line height so appearance/disappearance of a comma doesn't
        # nudge the note downward.
        self._value.setMinimumHeight(28)

        self._note = QLabel("")
        self._note.setStyleSheet(
            "color:#8fbcff;font-size:10px;font-style:italic;")
        self._note.setWordWrap(True)
        # Reserve two-line vertical space so descenders (g/p/y) aren't clipped
        # and longer strings can wrap without pushing into neighbouring tiles.
        self._note.setMinimumHeight(32)
        self._note.setMaximumHeight(32)

        # D-112: per-field age badge. Format: "● 0.3 s" or "● never".
        # Optional — set_age(...) is a no-op-friendly separate method, so
        # tiles that don't track age (thermocouples, DHT — read fresh each
        # tick) simply never call it and the badge stays at "" hidden.
        self._age = QLabel("")
        self._age.setStyleSheet(
            f"color:{self._AGE_NEVER};font-size:10px;"
            "font-family:'Consolas','Menlo',monospace;")
        self._age.setMinimumHeight(14)
        self._age.setMaximumHeight(14)

        v.addWidget(self._name)
        v.addWidget(self._value)
        v.addWidget(self._note)
        v.addWidget(self._age)

    def set(self, value: str, note: str = "", colour: str = "#eee") -> None:
        suffix = f" {self._unit}" if self._unit else ""
        self._value.setText(f"{value}{suffix}")
        # Only rewrite the stylesheet when the colour actually changed —
        # setStyleSheet forces a full re-parse and re-layout every call.
        if colour != self._last_colour:
            self._last_colour = colour
            self._value.setStyleSheet(
                f"color:{colour};font-size:22px;font-weight:700;"
                "font-family:'Consolas','Menlo','DejaVu Sans Mono',monospace;")
        # Same guard on the note — text-only changes are cheap; style stays.
        self._note.setText(note)

    def set_age(self, age_ms: int | None) -> None:
        """D-112: update the per-field age badge and dim tile background
        when the field is stale. `age_ms = -1` (firmware sentinel) or
        None (no telemetry yet) both display as 'never'."""
        if age_ms is None or age_ms < 0:
            colour = self._AGE_NEVER
            text = "● never"
            dim = True
        elif age_ms < self.FRESH_MS:
            colour = self._AGE_FRESH
            text = f"● {age_ms/1000:.1f} s"
            dim = False
        elif age_ms < self.SLOW_MS:
            colour = self._AGE_SLOW
            text = f"● {age_ms/1000:.1f} s slow"
            dim = False
        else:
            colour = self._AGE_STALE
            text = f"● {age_ms/1000:.1f} s STALE"
            dim = True
        self._age.setText(text)
        if colour != self._last_age_colour:
            self._last_age_colour = colour
            self._age.setStyleSheet(
                f"color:{colour};font-size:10px;"
                "font-family:'Consolas','Menlo',monospace;")
        if dim != self._last_frame_dim:
            self._last_frame_dim = dim
            self.setStyleSheet(self._frame_style_dim if dim
                                else self._frame_style_live)


# ─────────────────────────────────────────────────────────────────────────────
# Stopwatch — big red-on-black digital
# ─────────────────────────────────────────────────────────────────────────────
class Stopwatch(QLabel):
    def __init__(self, parent=None):
        super().__init__("00.0", parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            "QLabel { color:#ff9040; background:#000; border:1px solid #333;"
            "  border-radius:6px; font-family: 'Consolas','Menlo',monospace;"
            "  font-size:40px; padding:8px; }")
        self._t0 = None
        self._t = QTimer(self); self._t.setInterval(80); self._t.timeout.connect(self._tick)

    def start(self) -> None:
        self._t0 = monotonic(); self._t.start()

    def stop(self) -> None:
        self._t.stop()

    def reset(self) -> None:
        self._t0 = None; self.setText("00.0"); self._t.stop()

    def elapsed(self) -> float:
        return 0.0 if self._t0 is None else monotonic() - self._t0

    def _tick(self):
        if self._t0 is None: return
        el = self.elapsed()
        self.setText(f"{el:05.1f}")


# ─────────────────────────────────────────────────────────────────────────────
# Checklist row — coloured dot + label + one-line result
# ─────────────────────────────────────────────────────────────────────────────
class ChecklistRow(QWidget):
    STATES = {
        "pending":  "#555",
        "active":   "#f0ad4e",
        "done":     "#5cb85c",
        "failed":   "#d9534f",
        "na":       "#333",
    }

    # Emitted when the operator clicks the row. Wiring is optional — screens
    # that want a click-to-redo affordance connect to it.
    clicked = pyqtSignal()

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        self._state = "pending"
        h = QHBoxLayout(self); h.setContentsMargins(6, 3, 6, 3); h.setSpacing(8)
        self._dot = QLabel("●"); self._dot.setFixedWidth(16)
        self._label = QLabel(label); self._label.setStyleSheet("color:#eee;")
        self._result = QLabel(""); self._result.setStyleSheet(
            "color:#8fbcff;font-style:italic;")
        h.addWidget(self._dot); h.addWidget(self._label, 1); h.addWidget(self._result)
        self._apply()
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, ev):
        self.clicked.emit()
        super().mousePressEvent(ev)

    def set_state(self, state: str, result: str = "") -> None:
        self._state = state; self._result.setText(result); self._apply()

    def _apply(self):
        self._dot.setStyleSheet(f"color:{self.STATES.get(self._state, '#555')};font-size:18px;")
        if self._state == "na":
            self._label.setStyleSheet("color:#666;")
        else:
            self._label.setStyleSheet("color:#eee;")


# ─────────────────────────────────────────────────────────────────────────────
# Big-orders label — the instruction shown in the middle panel
# ─────────────────────────────────────────────────────────────────────────────
class OrderLabel(QLabel):
    def __init__(self, parent=None):
        super().__init__("", parent)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            "QLabel { color:#fff; font-size:24px; font-weight:600;"
            "  background:#233; border:1px solid #445; border-radius:8px;"
            "  padding:20px; }")

    def energise(self, msg: str):
        self.setText("⚡  " + msg)
        self.setStyleSheet(
            "QLabel { color:#000; font-size:26px; font-weight:800;"
            "  background:#f0ad4e; border:2px solid #a37116; border-radius:8px;"
            "  padding:20px; }")

    def de_energise(self, msg: str):
        self.setText("🔌  " + msg)
        self.setStyleSheet(
            "QLabel { color:#fff; font-size:24px; font-weight:600;"
            "  background:#5cb85c; border:2px solid #2f6b31; border-radius:8px;"
            "  padding:20px; }")

    def info(self, msg: str):
        self.setText(msg)
        self.setStyleSheet(
            "QLabel { color:#fff; font-size:22px; font-weight:600;"
            "  background:#233; border:1px solid #445; border-radius:8px;"
            "  padding:20px; }")

    def warn(self, msg: str):
        self.setText("⚠  " + msg)
        self.setStyleSheet(
            "QLabel { color:#fff; font-size:22px; font-weight:700;"
            "  background:#d9534f; border:2px solid #7a2f2c; border-radius:8px;"
            "  padding:20px; }")
