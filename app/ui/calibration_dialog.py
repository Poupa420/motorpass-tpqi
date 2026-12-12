"""D-116 — per-unit PZEM CT calibration dialog.

A calibration belongs to ONE physical PZEM (`unit_label`). Each point pairs a
typed clamp-meter reading with the PZEM current captured live from the
stream at the instant "Add point" is clicked. PZEM values are never typed,
so every one is the raw stream value (`pzem_a_is_raw = True`) and carries
its D-112 age. Save stays disabled until `CtCalibration.refusal_reason()`
is None.
"""
from __future__ import annotations

from typing import Callable, Optional

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from ..config import CLAMP_POSITIONS
from ..corrections import CtCalibration, fit_unit_calibration, sanity_check

_CLAMP_LABELS = {
    "single_conductor": "on the single motor lead (reads motor current)",
    "around_loop_bundle": "around the CT loop bundle (reads N_loops × current)",
}
# D-114 Lock 3 age budget (3.0 s): a point whose PZEM current is older than
# this is not "the PZEM value at that instant".
FRESH_AGE_MS = 3000
_COLS = ["KKTC time", "PZEM I raw (A)", "I age (ms)", "Clamp (A)", "Load"]


class CalibrationDialog(QDialog):
    """`latest()` → (SlowSample|None, AgeSample|None, kktc_iso|None, millis|None)."""

    def __init__(self, current: CtCalibration, latest: Callable[[], tuple],
                 energise: Optional[Callable[[], None]] = None,
                 de_energise: Optional[Callable[[], None]] = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("PZEM CT calibration (D-116)")
        self._latest = latest
        self._energise, self._de_energise = energise, de_energise
        self._energised_here = False
        self._points: list[dict] = []
        v = QVBoxLayout(self)
        v.addWidget(QLabel(
            "I_true = a · (I_pzem_raw / N_loops) + b — fitted from ≥3 clamp readings at "
            "different loads.\nRun loads through the SSR-switched socket (motor no-load, "
            "kettle, heater, lamp…). Read the clamp, type it, click Add point."))

        form = QFormLayout()
        self.ed_unit = QLineEdit(current.unit_label)
        self.ed_unit.setPlaceholderText("e.g. PZEM-004T-100A #2 (2026-10-24)")
        self.sp_n = QSpinBox(); self.sp_n.setRange(1, 20)
        self.sp_n.setValue(current.n_loops if current.unit_label else 1)
        self.cb_clamp = QComboBox(); self.cb_clamp.addItem("— choose —", "")
        for key in CLAMP_POSITIONS:
            self.cb_clamp.addItem(_CLAMP_LABELS[key], key)
        form.addRow("PZEM unit label:", self.ed_unit)
        form.addRow("N_loops (motor live wire passes through CT):", self.sp_n)
        form.addRow("Clamp jaw position:", self.cb_clamp)
        form.addRow("PZEM values:", QLabel("raw stream values, captured live (pzem_a_is_raw = true)"))
        v.addLayout(form)

        row = QHBoxLayout()
        b_on = QPushButton("Energise load (M1)"); b_on.clicked.connect(self._on)
        b_off = QPushButton("De-energise (M0)"); b_off.clicked.connect(self._off)
        b_on.setEnabled(energise is not None); b_off.setEnabled(de_energise is not None)
        row.addWidget(b_on); row.addWidget(b_off)
        v.addLayout(row)
        self.lbl_live = QLabel("Live PZEM: —"); v.addWidget(self.lbl_live)

        row = QHBoxLayout()
        self.sp_clamp = QDoubleSpinBox(); self.sp_clamp.setRange(0.0, 100.0)
        self.sp_clamp.setDecimals(3); self.sp_clamp.setSuffix(" A")
        self.ed_load = QLineEdit(); self.ed_load.setPlaceholderText("load, e.g. kettle")
        b_add = QPushButton("Add point"); b_add.clicked.connect(self._add_point)
        b_del = QPushButton("Remove selected"); b_del.clicked.connect(self._remove_point)
        for w in (QLabel("Clamp reading:"), self.sp_clamp, self.ed_load, b_add, b_del):
            row.addWidget(w)
        v.addLayout(row)

        self.table = QTableWidget(0, len(_COLS)); self.table.setHorizontalHeaderLabels(_COLS)
        v.addWidget(self.table)
        self.lbl_status = QLabel(""); self.lbl_status.setWordWrap(True); v.addWidget(self.lbl_status)

        self.btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.btns.accepted.connect(self.accept); self.btns.rejected.connect(self.reject)
        v.addWidget(self.btns)

        for sig in (self.ed_unit.textChanged, self.sp_n.valueChanged,
                    self.cb_clamp.currentIndexChanged):
            sig.connect(self._refresh)
        self._timer = QTimer(self); self._timer.setInterval(250)
        self._timer.timeout.connect(self._show_live); self._timer.start()
        self._refresh()

    # ---- energise (only what this dialog switched on is switched off on close)
    def _on(self):
        if self._energise:
            self._energise(); self._energised_here = True

    def _off(self):
        if self._de_energise:
            self._de_energise()
        self._energised_here = False

    def done(self, r):
        if self._energised_here:
            self._off()
        self._timer.stop()
        super().done(r)

    # ---- points
    def _show_live(self):
        slow, age, _, _ = self._latest()
        if slow is None:
            self.lbl_live.setText("Live PZEM: no sample yet"); return
        i_age = "?" if age is None else age.i_age_ms
        self.lbl_live.setText(f"Live PZEM: I_raw = {slow.I_pzem:.3f} A (age {i_age} ms) · "
                              f"V = {slow.V:.1f} V · P = {slow.P:.1f} W · PF = {slow.PF:.2f}")

    def _add_point(self):
        slow, age, t, millis = self._latest()
        i_age = None if age is None else age.i_age_ms
        if slow is None or i_age is None or not 0 <= i_age <= FRESH_AGE_MS:
            self.lbl_status.setText(f"Not added: PZEM current not fresh (age {i_age} ms, "
                                    f"need 0–{FRESH_AGE_MS}). Wait for a fresh reading.")
            return
        self._points.append({
            "kktc_time": t, "millis": millis, "pzem_a": slow.I_pzem, "i_age_ms": i_age,
            "V": slow.V, "P": slow.P, "PF": slow.PF, "clamp_a": self.sp_clamp.value(),
            "load_note": self.ed_load.text().strip(), "n_loops": self.sp_n.value()})
        self._refresh()

    def _remove_point(self):
        r = self.table.currentRow()
        if 0 <= r < len(self._points):
            del self._points[r]
            self._refresh()

    # ---- result
    def calibration(self) -> CtCalibration:
        clamp = self.cb_clamp.currentData() or ""
        a, b = (fit_unit_calibration(self._points, self.sp_n.value(), True, clamp)
                if clamp else (1.0, 0.0))
        return CtCalibration(n_loops=self.sp_n.value(), a=a, b=b,
                             clamp_readings=list(self._points),
                             unit_label=self.ed_unit.text().strip(),
                             pzem_a_is_raw=True, clamp_position=clamp)

    def _refresh(self):
        # N_loops and clamp position define what every point means: lock them
        # once points exist (re-threading the CT invalidates earlier points).
        self.sp_n.setEnabled(not self._points)
        self.cb_clamp.setEnabled(not self._points)
        self.table.setRowCount(len(self._points))
        for i, p in enumerate(self._points):
            for j, val in enumerate((p["kktc_time"], f"{p['pzem_a']:.3f}", str(p["i_age_ms"]),
                                     f"{p['clamp_a']:.3f}", p["load_note"])):
                self.table.setItem(i, j, QTableWidgetItem(str(val)))
        cal = self.calibration()
        why = cal.refusal_reason()
        warn = sanity_check(cal) if why is None else None
        fit = f"fit: a = {cal.a:.4f}, b = {cal.b:+.4f} A" if len(self._points) >= 2 else ""
        self.lbl_status.setText(" · ".join(x for x in (
            fit, f"NOT SAVABLE: {why}" if why else "savable", warn or "") if x))
        self.btns.button(QDialogButtonBox.StandardButton.Save).setEnabled(why is None)  # type: ignore[union-attr]
