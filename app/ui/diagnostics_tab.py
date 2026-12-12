"""Diagnostic Findings tab for the Data Review screen (D-37).

Reads `<base>/data/<mid>/diagnostics.json` and shows:
  • Ranked hypotheses with confidence bars + reasoning + citations
  • The full primitives table (raw signals fed into the engine) for audit

Confidence numbers are ORDINAL RANKING AID, not calibrated probabilities —
this is stated on every tab load.
"""
from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

_HDR_STYLE = "color:#eee; font-size:18px; font-weight:600;"
_MUTED_STYLE = "color:#8fbcff; font-style:italic;"
_KV_KEY = "color:#aaa; font-family:'Consolas','Menlo',monospace;"
_KV_VAL = "color:#eee; font-family:'Consolas','Menlo',monospace;"
_BTN_TOOL = (
    "QPushButton { background:#252525; color:#eee; font-size:12px;"
    "  border:1px solid #444; border-radius:4px; padding:4px 10px;}"
)


def _confidence_colour(pct: float) -> str:
    if pct >= 60.0: return "#d9534f"          # red — alert threshold
    if pct >= 40.0: return "#f0ad4e"          # amber
    return "#5cb85c"                          # green


class DiagnosticsFindingsTab(QWidget):
    """Loads a motor's `diagnostics.json` and renders ranked hypotheses."""

    def __init__(self, base_dir: Path, parent=None):
        super().__init__(parent)
        self.base_dir = Path(base_dir)
        self._current_motor: str | None = None

        outer = QVBoxLayout(self); outer.setContentsMargins(4, 8, 4, 4)
        self._title = QLabel(""); self._title.setStyleSheet(_HDR_STYLE)
        outer.addWidget(self._title)

        self._banner = QLabel(
            "Ordinal ranking aid — confidence is NOT a calibrated probability. "
            "Every rule is cited inline in app/diagnostics.py per D-30. "
            "See DEVIATIONS_LOG D-37.")
        self._banner.setStyleSheet(_MUTED_STYLE)
        self._banner.setWordWrap(True)
        outer.addWidget(self._banner)

        # ── Toolbar: bearing fault-freq calculator (D-71) + Bayesian toggle (D-74)
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("Bearing:"))
        self._bearing_cb = QComboBox()
        from ..fft_vibration import BEARING_LIBRARY
        self._bearing_cb.addItems(sorted(BEARING_LIBRARY.keys()))
        self._bearing_cb.setCurrentText("6203")
        toolbar.addWidget(self._bearing_cb)
        toolbar.addWidget(QLabel("Shaft RPM:"))
        self._rpm_spin = QSpinBox(); self._rpm_spin.setRange(0, 4000)
        self._rpm_spin.setValue(2800); self._rpm_spin.setSingleStep(100)
        toolbar.addWidget(self._rpm_spin)
        freq_btn = QPushButton("Fault freqs")
        freq_btn.setStyleSheet(_BTN_TOOL)
        freq_btn.clicked.connect(self._show_fault_freqs)
        toolbar.addWidget(freq_btn)
        toolbar.addStretch(1)
        self._bayes_chk = QCheckBox("Bayesian engine (D-74)")
        self._bayes_chk.stateChanged.connect(self._on_bayes_toggle)
        toolbar.addWidget(self._bayes_chk)
        outer.addLayout(toolbar)

        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { border: 0; }")
        outer.addWidget(scroll, 1)

        self._inner = QWidget()
        self._inner_v = QVBoxLayout(self._inner)
        self._inner_v.setContentsMargins(0, 0, 0, 0)
        self._inner_v.setSpacing(8)
        self._inner_v.addStretch(1)
        scroll.setWidget(self._inner)

    # ─────────── toolbar callbacks ───────────
    def _show_fault_freqs(self) -> None:
        """Calculate and display BPFO/BPFI/FTF/BSF for the selected bearing."""
        from ..fft_vibration import bearing_fault_freqs
        rpm = self._rpm_spin.value()
        bearing = self._bearing_cb.currentText()
        if rpm == 0:
            QMessageBox.information(self, "Shaft RPM", "Enter a non-zero shaft RPM.")
            return
        f_shaft = rpm / 60.0
        freqs = bearing_fault_freqs(f_shaft, bearing)
        nyquist = 50.0  # Hz (100 Hz stream)
        lines = [f"Bearing {bearing}  @ {rpm} RPM  (f_shaft = {f_shaft:.2f} Hz):\n"]
        for name, hz in freqs.items():
            note = "  ⚠ > Nyquist (50 Hz stream)" if hz > nyquist else ""
            lines.append(f"  {name} = {hz:.1f} Hz{note}")
        lines.append(
            "\nNyquist limit: 50 Hz (100 Hz stream). "
            "Use the T_fan burst command for 250 Hz / 125 Hz Nyquist."
        )
        QMessageBox.information(self, "Bearing fault frequencies", "\n".join(lines))

    def _on_bayes_toggle(self) -> None:
        """Re-render current motor with or without Bayesian panel."""
        if self._current_motor:
            # force re-render by clearing the cached motor id
            mid = self._current_motor
            self._current_motor = None
            self.set_motor(mid)

    def set_motor(self, motor_id: str) -> None:
        """Load the motor's diagnostics.json and rebuild the panel."""
        if not motor_id or motor_id == self._current_motor:
            return
        self._current_motor = motor_id
        p = self.base_dir / "data" / motor_id / "diagnostics.json"
        if not p.exists():
            self._render_missing(motor_id)
            return
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            self._render_error(motor_id, str(e))
            return
        self._render(motor_id, data)

    # ─────────── rendering ───────────
    def _clear_body(self) -> None:
        while self._inner_v.count() > 0:
            it = self._inner_v.takeAt(0)
            if it is None:
                continue
            w = it.widget()
            if w is not None:
                w.deleteLater()
        self._inner_v.addStretch(1)   # keep pusher at bottom

    def _add(self, w: QWidget) -> None:
        # Insert before the trailing stretch
        self._inner_v.insertWidget(self._inner_v.count() - 1, w)

    def _render_missing(self, motor_id: str) -> None:
        self._title.setText(f"{motor_id} — Diagnostic Findings")
        self._clear_body()
        note = QLabel(
            "No <code>diagnostics.json</code> found for this motor yet. "
            "It will be generated automatically when the motor is next opened "
            "in the test screen (auto-refresh on resume — D-35), when a test "
            "completes, or when you click <b>Recompute from raw</b> in the "
            "toolbar.")
        note.setStyleSheet("color:#eee;")
        note.setWordWrap(True)
        self._add(note)

    def _render_error(self, motor_id: str, err: str) -> None:
        self._title.setText(f"{motor_id} — Diagnostic Findings")
        self._clear_body()
        note = QLabel(f"Failed to read diagnostics.json: {err}")
        note.setStyleSheet("color:#d9534f;")
        note.setWordWrap(True)
        self._add(note)

    def _render(self, motor_id: str, data: dict) -> None:
        self._title.setText(f"{motor_id} — Diagnostic Findings")
        self._clear_body()
        ranked = data.get("ranked", []) or []
        if not ranked:
            note = QLabel(
                "No hypothesis reached the reporting threshold. Either the "
                "motor's signals fall within all healthy bands, or too few "
                "tests have been captured yet.")
            note.setStyleSheet("color:#5cb85c;")
            note.setWordWrap(True)
            self._add(note)
        else:
            for h in ranked:
                self._add(self._hypothesis_card(h))

        # ── Bayesian engine comparison (D-74) ────────────────────────────────
        if self._bayes_chk.isChecked():
            self._add(self._bayes_panel(data.get("primitives", {}) or {}))

        # Primitives audit table
        prim = data.get("primitives", {}) or {}
        prim_frame = QFrame()
        prim_frame.setStyleSheet(
            "QFrame { background:#1a1a1a; border:1px solid #333;"
            "  border-radius:6px; padding:8px; }")
        pv = QVBoxLayout(prim_frame); pv.setContentsMargins(8, 6, 8, 6)
        title = QLabel("Primitive signals fed into the engine")
        title.setStyleSheet(_HDR_STYLE)
        pv.addWidget(title)
        prov = prim.get("provenance", {}) or {}
        for key in sorted(prim.keys()):
            if key == "provenance":
                continue
            val = prim.get(key)
            row = QHBoxLayout()
            k = QLabel(f"{key}"); k.setStyleSheet(_KV_KEY); k.setFixedWidth(280)
            v = QLabel(f"{val}"); v.setStyleSheet(_KV_VAL)
            src = QLabel(prov.get(key, ""))
            src.setStyleSheet(_MUTED_STYLE)
            src.setWordWrap(True)
            row.addWidget(k); row.addWidget(v); row.addWidget(src, 1)
            row_w = QWidget(); row_w.setLayout(row)
            pv.addWidget(row_w)
        self._add(prim_frame)

    def _bayes_panel(self, primitives: dict) -> QWidget:
        """Build a Bayesian engine result panel from the stored primitives dict."""
        frame = QFrame()
        frame.setStyleSheet(
            "QFrame { background:#151a1f; border:1px solid #2a3a4a;"
            "  border-radius:6px; padding:8px; }")
        v = QVBoxLayout(frame); v.setContentsMargins(10, 8, 10, 8); v.setSpacing(4)
        hdr = QLabel("Bayesian engine (D-74) — parallel view")
        hdr.setStyleSheet("color:#8fbcff; font-size:14px; font-weight:700;")
        v.addWidget(hdr)
        note = QLabel(
            "Log-domain posterior: priors from D-19, likelihoods from D-37 rule weights. "
            "Confidence scale is the same ordinal ranking aid as the rule engine.")
        note.setStyleSheet(_MUTED_STYLE); note.setWordWrap(True)
        v.addWidget(note)

        try:
            from ..bayes_diagnostics import rank_faults
            from ..diagnostics import DiagnosticPrimitives
            prim_kwargs = {k: v2 for k, v2 in primitives.items() if k != "provenance"}
            prim = DiagnosticPrimitives(**prim_kwargs)
            result = rank_faults(prim)
        except Exception as e:
            err = QLabel(f"Bayesian engine error: {e}")
            err.setStyleSheet("color:#d9534f;"); v.addWidget(err)
            return frame

        for h in result.ranked[:5]:  # show top-5
            row = QHBoxLayout()
            colour = _confidence_colour(h["posterior"] * 100)
            name_lbl = QLabel(h.get("display_name", h["fault_id"]))
            name_lbl.setStyleSheet("color:#eee;")
            pct_lbl = QLabel(f"{h['posterior']*100:.1f}%")
            pct_lbl.setStyleSheet(f"color:{colour}; font-family:'Consolas','Menlo',monospace; font-weight:700;")
            pct_lbl.setFixedWidth(60)
            pct_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            bar = QProgressBar(); bar.setRange(0, 100); bar.setValue(int(h["posterior"] * 100))
            bar.setTextVisible(False); bar.setFixedHeight(5)
            bar.setStyleSheet(
                "QProgressBar { border: 0; background:#222; border-radius:2px; }"
                f"QProgressBar::chunk {{ background:{colour}; border-radius:2px; }}")
            row.addWidget(name_lbl, 1); row.addWidget(bar, 2); row.addWidget(pct_lbl)
            row_w = QWidget(); row_w.setLayout(row)
            v.addWidget(row_w)

        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return frame

    def _hypothesis_card(self, h: dict) -> QWidget:
        conf = float(h.get("confidence", 0.0))
        colour = _confidence_colour(conf)
        card = QFrame()
        card.setStyleSheet(
            "QFrame { background:#141414; border:1px solid #2a2a2a;"
            "  border-radius:6px; padding:10px; }")
        v = QVBoxLayout(card); v.setContentsMargins(10, 8, 10, 8); v.setSpacing(6)

        # Header row
        hdr = QHBoxLayout()
        name = QLabel(f"<b>{h.get('display_name', h.get('fault_id', ''))}</b>")
        name.setStyleSheet("color:#eee; font-size:15px;")
        pct = QLabel(f"{conf:.0f}%")
        pct.setStyleSheet(
            f"color:{colour}; font-family:'Consolas','Menlo',monospace;"
            "font-size:16px; font-weight:700;")
        pct.setFixedWidth(70)
        pct.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        subsystem = QLabel(f"[{h.get('subsystem','?')}]")
        subsystem.setStyleSheet("color:#8fbcff; font-family:'Consolas','Menlo',monospace;")
        hdr.addWidget(name, 1); hdr.addWidget(subsystem); hdr.addWidget(pct)
        v.addLayout(hdr)

        # Confidence bar
        bar = QProgressBar(); bar.setRange(0, 100); bar.setValue(int(conf))
        bar.setTextVisible(False); bar.setFixedHeight(6)
        bar.setStyleSheet(
            "QProgressBar { border: 0; background:#222; border-radius:3px; }"
            f"QProgressBar::chunk {{ background:{colour}; border-radius:3px; }}")
        v.addWidget(bar)

        # Matched symptoms
        matched = h.get("matched_symptoms", []) or []
        if matched:
            for m in matched:
                lbl = QLabel(f"  ✓ {m}")
                lbl.setStyleSheet("color:#5cb85c;")
                lbl.setWordWrap(True)
                v.addWidget(lbl)

        # Exclusions applied
        excl = h.get("exclusions_applied", []) or []
        for e in excl:
            lbl = QLabel(f"  − {e}")
            lbl.setStyleSheet("color:#f0ad4e;")
            lbl.setWordWrap(True)
            v.addWidget(lbl)

        # Reasoning
        reasoning = h.get("plain_reasoning", "")
        if reasoning:
            rl = QLabel(reasoning); rl.setStyleSheet("color:#bbb; font-style:italic;")
            rl.setWordWrap(True); v.addWidget(rl)

        # Citations (collapsed under a small label)
        cites = h.get("citations", []) or []
        if cites:
            cite_label = QLabel(
                "<b>Sources:</b> " + "<br>".join(f"&nbsp;&nbsp;• {c}" for c in cites))
            cite_label.setStyleSheet("color:#8fbcff; font-size:11px;")
            cite_label.setWordWrap(True)
            v.addWidget(cite_label)

        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return card
