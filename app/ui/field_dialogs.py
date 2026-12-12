"""D-225 — shop-day dialogs: no command line on shop day. Every dialog is a thin
face on app.field_ops (one owner). Plain words, big result text."""
from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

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
    QVBoxLayout,
)

from .. import field_ops
from ..config import KKTC_TZ

_BIG = "font-size:15px; font-weight:bold; padding:6px;"


def _spin(lo: float, hi: float, dec: int, val: float = 0.0, suffix: str = "") -> QDoubleSpinBox:
    s = QDoubleSpinBox(); s.setRange(lo, hi); s.setDecimals(dec); s.setValue(val)
    if suffix:
        s.setSuffix(suffix)
    return s


def _result_label() -> QLabel:
    lab = QLabel(""); lab.setWordWrap(True); lab.setStyleSheet(_BIG)
    return lab


class PhaseCheckDialog(QDialog):
    """Calibration → Meter phase check (capacitor). NO motor connected."""

    def __init__(self, root: Path, read_meter: Callable[[], tuple], energise=None, de_energise=None,
                 parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Meter phase check — run capacitor ONLY")
        self.root, self._read, self._on, self._off = Path(root), read_meter, energise, de_energise
        self.outcome: Optional[dict] = None
        v = QVBoxLayout(self)
        v.addWidget(QLabel(
            "<b>1.</b> Plug ONLY a motor run capacitor (≥ 400 V AC, 16–30 µF) into the motor socket.<br>"
            "<b>2.</b> Press <b>Switch ON</b>, wait 10 s, press <b>Read meter now</b>, then <b>Switch OFF</b>.<br>"
            "<b>3.</b> Discharge the capacitor before touching it.<br>"
            "<b>4.</b> Type the µF on the capacitor label and press <b>Check</b>."))
        row = QHBoxLayout()
        self.b_on, self.b_off, self.b_read = QPushButton("Switch ON"), QPushButton("Switch OFF"), QPushButton("Read meter now")
        for b in (self.b_on, self.b_off, self.b_read):
            row.addWidget(b)
        self.b_on.clicked.connect(lambda: self._on and self._on())
        self.b_off.clicked.connect(lambda: self._off and self._off())
        self.b_read.clicked.connect(self._fill)
        v.addLayout(row)
        f = QFormLayout()
        self.v, self.i, self.p = _spin(0, 300, 1, suffix=" V"), _spin(0, 20, 3, suffix=" A"), _spin(-50, 500, 1, suffix=" W")
        self.uf = _spin(0, 100, 1, 20.0, " µF")
        f.addRow("Voltage", self.v); f.addRow("Current", self.i); f.addRow("Power", self.p)
        f.addRow("Capacitor label", self.uf)
        v.addLayout(f)
        self.b_check = QPushButton("Check"); self.b_check.clicked.connect(self.check)
        v.addWidget(self.b_check)
        self.out = _result_label(); v.addWidget(self.out)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close); bb.rejected.connect(self.reject)
        v.addWidget(bb)

    def _fill(self) -> None:
        vv, ii, pp = self._read()
        if any(x is None or not math.isfinite(x) for x in (vv, ii, pp)):
            self.out.setText("No fresh calibrated meter reading — is the rig connected and the capacitor ON?")
            return
        self.v.setValue(vv); self.i.setValue(ii); self.p.setValue(pp)

    def check(self) -> dict:
        r = field_ops.phase_check(self.root, self.v.value(), self.i.value(), self.p.value(),
                                  self.uf.value() or None)
        self.outcome = r
        lines = [r["verdict"]]
        for m in r["motors"]:
            lines.append(f"{m['motor']}: bound {m['bound_before_w']} → {m['bound_after_w']} W — "
                         + ("KEEP in the packet" if m["survives"] else "DROP from the packet"))
        if not r["redo_reasons"]:
            lines.append("Saved. Reports will use it (menu 3 of ./tpqi.sh after the day).")
        self.out.setText("\n".join(lines))
        self.out.setStyleSheet(_BIG + ("color:#b00020;" if r["redo_reasons"] else "color:#1b5e20;"))
        return r


class LinkMotorDialog(QDialog):
    """Shown when a NEW motor folder is created: what is this motor?"""

    def __init__(self, root: Path, new_id: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("What is this motor?")
        self.root, self.new_id, self.message = Path(root), new_id, ""
        v = QVBoxLayout(self)
        v.addWidget(QLabel(f"<b>{new_id}</b> is …"))
        self.kind = QComboBox()
        self.kind.addItem("a NEW motor (no link)", "")
        for k, txt in field_ops.PURPOSES.items():
            self.kind.addItem(txt, k)
        self.orig = QComboBox()
        for m in field_ops.motors(self.root):
            if m != new_id:
                self.orig.addItem(m)
        self.note = QLineEdit(); self.note.setPlaceholderText("optional note (e.g. 'customer pump, Girne')")
        f = QFormLayout(); f.addRow("This motor is", self.kind); f.addRow("… of motor", self.orig)
        f.addRow("Note", self.note); v.addLayout(f)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        bb.accepted.connect(self.save); v.addWidget(bb)

    def save(self) -> None:
        purpose = self.kind.currentData()
        if purpose:
            _, self.message = field_ops.link_motor(self.root, self.new_id, self.orig.currentText(),
                                                    purpose, self.note.text())
        self.accept()


class ReferenceDialog(QDialog):
    def __init__(self, root: Path, current: Optional[str] = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Set rewind reference (TPQI v2 verdict)")
        self.root, self.message = Path(root), ""
        ms = field_ops.motors(self.root)
        self.rew, self.ref = QComboBox(), QComboBox()
        self.rew.addItems(ms); self.ref.addItems(ms)
        if current in ms:
            self.rew.setCurrentText(current)
        self.src = QComboBox()
        self.src.addItem("the SAME motor tested BEFORE the rewind", "pre_rewind_same_unit")
        self.src.addItem("a NEW motor of the same model", "new_same_model_unit")
        v = QVBoxLayout(self); f = QFormLayout()
        f.addRow("Rewound motor", self.rew); f.addRow("Reference motor", self.ref); f.addRow("The reference is", self.src)
        v.addLayout(f)
        self.out = _result_label(); v.addWidget(self.out)
        b = QPushButton("Set reference and give the verdict"); b.clicked.connect(self.apply); v.addWidget(b)

    def apply(self) -> None:
        _, self.message = field_ops.set_reference(self.root, self.rew.currentText(), self.ref.currentText(),
                                                   self.src.currentData())
        self.out.setText(self.message)


class SeededFaultDialog(QDialog):
    def __init__(self, root: Path, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Seeded-fault result")
        self.root = Path(root)
        self.outcome: Optional[dict] = None
        ms = field_ops.motors(self.root)
        self.base, self.seeded = QComboBox(), QComboBox()
        self.base.addItems(ms); self.seeded.addItems(ms)
        self.inl = _spin(0, 20, 2, 2.0, " A")
        self.plan = QLabel(""); self.plan.setWordWrap(True)
        self.inl.valueChanged.connect(self._plan); self._plan()
        self.dr, self.len = _spin(0, 50, 3, suffix=" Ω"), _spin(0, 500, 1, suffix=" m")
        v = QVBoxLayout(self); f = QFormLayout()
        f.addRow("No-load current of the motor", self.inl); f.addRow("Wire plan", self.plan)
        f.addRow("Normal run (motor folder)", self.base); f.addRow("Run with the wire", self.seeded)
        f.addRow("ΔR measured with the multimeter", self.dr); f.addRow("Wire length", self.len)
        v.addLayout(f)
        self.out = _result_label(); v.addWidget(self.out)
        b = QPushButton("Compute and save"); b.clicked.connect(self.apply); v.addWidget(b)

    def _plan(self) -> None:
        if self.inl.value() <= 0:
            return
        w = field_ops.wire_plan(self.inl.value())
        self.plan.setText(f"ΔR ≈ {w['delta_r_ohm']} Ω, wire Ø ≥ {w['wire_d_mm']} mm, about {w['length_m']} m "
                          f"(≈ {w['signal_w']} W). {w['advice']}")

    def apply(self) -> None:
        ok, r = field_ops.seeded_fault(self.root, self.base.currentText(), self.seeded.currentText(),
                                       self.dr.value(), self.len.value() or None)
        self.outcome = r
        self.out.setText(r.get("verdict", "") + (f"\nmeasured {r['dp_measured_w']} W vs predicted "
                                                 f"{r['dp_predicted_w']} W (u {r['u_w']} W)" if ok else ""))


class EnergyInputsDialog(QDialog):
    def __init__(self, root: Path, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Energy inputs — what people told you")
        self.root = Path(root)
        self.saved: Optional[dict] = None
        self.hpd, self.months = _spin(0, 24, 1, 0.0, " h/day"), _spin(0, 12, 1, 0.0, " months/yr")
        self.hsrc = QLineEdit(); self.hsrc.setPlaceholderText("who said it (e.g. 'customer of motor 20112026#1')")
        self.rw = QSpinBox(); self.rw.setRange(0, 100000)
        self.rwsrc = QLineEdit(); self.rwsrc.setPlaceholderText("who said it (e.g. 'shop owner')")
        self.fx = _spin(0, 1000, 2, 0.0, " TL per USD")
        self.fxdate = QLineEdit(datetime.now(KKTC_TZ).date().isoformat())
        self.fxsrc = QLineEdit(); self.fxsrc.setPlaceholderText("where from (e.g. 'bank board, Lefkoşa')")
        v = QVBoxLayout(self); f = QFormLayout()
        f.addRow("Pump runs", self.hpd); f.addRow("for", self.months); f.addRow("Hours source", self.hsrc)
        f.addRow("Shop rewinds per year", self.rw); f.addRow("Rewinds source", self.rwsrc)
        f.addRow("Exchange rate", self.fx); f.addRow("Rate date", self.fxdate); f.addRow("Rate source", self.fxsrc)
        v.addLayout(f)
        v.addWidget(QLabel("Leave 0 for anything nobody told you — it stays 'insufficient data', never a guess."))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.save); bb.rejected.connect(self.reject); v.addWidget(bb)

    def save(self) -> None:
        self.saved = field_ops.save_energy_inputs(
            self.root, hours_per_day=self.hpd.value() or None, months_per_year=self.months.value() or None,
            hours_source=self.hsrc.text().strip() or "operator, source not typed",
            rewinds_per_year=self.rw.value() or None, rewinds_source=self.rwsrc.text().strip(),
            tl_per_usd=self.fx.value() or None, fx_date=self.fxdate.text().strip(),
            fx_source=self.fxsrc.text().strip())
        self.accept()
