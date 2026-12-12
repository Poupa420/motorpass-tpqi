"""Motor-ID entry — DDMMYYYY#N with duplicate-block + resume prompt."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from .. import session_cache
from ..config import KKTC_TZ, REQUIRED_TESTS
from ..storage import MotorFolder, MotorId, is_new_motor

#  Bearing-condition options (key, human label)
#  Matters because it's a covariate for vibration + cycling drift downstream.
BEARING_OPTIONS = [
    ("both_new",  "Both bearings NEW"),
    ("de_new",    "DE only NEW (NDE old)"),
    ("nde_new",   "NDE only NEW (DE old)"),
    ("both_old",  "Both OLD but working fine"),
    ("unknown",   "Unknown / not disclosed"),
]


class MotorIdScreen(QWidget):
    """Emits `accepted(motor_id_str, resume_bool, has_pump_bool, bearings_key)`."""
    accepted = pyqtSignal(str, bool, bool, str)
    back_clicked = pyqtSignal()

    def __init__(self, base_dir: Path, parent=None,
                 is_in_session=None):
        """
        is_in_session: optional callable `str -> bool`. When set, `_go()` skips
        the "Resume?" dialog for any motor_id the caller reports as already in
        the current in-app session (e.g. after Back→Continue on the same ID).
        """
        super().__init__(parent)
        self.base_dir = Path(base_dir)
        self._is_in_session = is_in_session or (lambda _mid: False)

        v = QVBoxLayout(self); v.setContentsMargins(80, 60, 80, 60); v.setSpacing(24)

        title = QLabel("Motor ID")
        f = QFont(); f.setPointSize(28); f.setBold(True); title.setFont(f)
        title.setStyleSheet("color:#eee;")

        hint = QLabel(f"Format: DDMMYYYY#N   e.g. {datetime.now(KKTC_TZ).strftime('%d%m%Y')}#1")
        hint.setStyleSheet("color:#8fbcff; font-size:14px;")

        self._input = QLineEdit()
        self._input.setPlaceholderText("DDMMYYYY#N")
        self._input.setMaxLength(12)
        self._input.setStyleSheet(
            "QLineEdit { background:#111; color:#fff; font-size:26px;"
            "  padding:10px; border:1px solid #333; border-radius:6px;}")
        self._input.textChanged.connect(self._on_change)
        # Enter in the ID field triggers Continue (if valid).
        self._input.returnPressed.connect(self._enter_pressed)

        # ── PUMP (left half of the question row) ──────────────────────
        pump_box = QFrame(); pump_box.setStyleSheet(
            "QFrame { background:#1a1a1a; border:1px solid #333; border-radius:8px;"
            "  padding:12px;}")
        ph = QVBoxLayout(pump_box); ph.setSpacing(6)
        pump_label = QLabel("Motor arrived WITH a pump attached?")
        pump_label.setStyleSheet("color:#eee; font-size:15px; font-weight:600;")
        pump_rb_row = QHBoxLayout()
        self._pump_yes = QRadioButton("YES");   self._pump_no = QRadioButton("NO")
        self._pump_no.setChecked(True)
        for rb in (self._pump_yes, self._pump_no):
            rb.setStyleSheet("color:#eee; font-size:15px; padding:4px 12px;")
        self._pump_grp = QButtonGroup(self)
        self._pump_grp.addButton(self._pump_yes); self._pump_grp.addButton(self._pump_no)
        pump_rb_row.addWidget(self._pump_yes); pump_rb_row.addWidget(self._pump_no); pump_rb_row.addStretch(1)
        ph.addWidget(pump_label); ph.addLayout(pump_rb_row)

        # ── BEARINGS (right half of the question row) ─────────────────
        # Correlates with vibration + cycling drift downstream. Combo box
        # keeps 5 options readable without eating horizontal space.
        bear_box = QFrame(); bear_box.setStyleSheet(
            "QFrame { background:#1a1a1a; border:1px solid #333; border-radius:8px;"
            "  padding:12px;}")
        bh = QVBoxLayout(bear_box); bh.setSpacing(6)
        bear_label = QLabel("Bearing condition (from the workshop)")
        bear_label.setStyleSheet("color:#eee; font-size:15px; font-weight:600;")
        self._bear_combo = QComboBox()
        for key, human in BEARING_OPTIONS:
            self._bear_combo.addItem(human, key)
        # Default to 'unknown' so we don't imply a claim the workshop didn't make.
        self._bear_combo.setCurrentIndex(
            [k for k, _ in BEARING_OPTIONS].index("unknown"))
        self._bear_combo.setStyleSheet(
            "QComboBox { background:#111; color:#eee; font-size:14px;"
            "  padding:6px 10px; border:1px solid #333; border-radius:5px;}"
            "QComboBox::drop-down { border:0;}"
            "QComboBox QAbstractItemView { background:#111; color:#eee;"
            "  selection-background-color:#2b5f2b;}")
        bh.addWidget(bear_label); bh.addWidget(self._bear_combo)

        # ── Combined question row ─────────────────────────────────────
        question_row = QHBoxLayout(); question_row.setSpacing(16)
        question_row.addWidget(pump_box, 1); question_row.addWidget(bear_box, 1)

        self._status = QLabel(""); self._status.setStyleSheet("color:#f0ad4e;")

        row = QHBoxLayout()
        back = QPushButton("Back");  back.setStyleSheet(_BTN_MUTED)
        self._next = QPushButton("Continue →");  self._next.setStyleSheet(_BTN_PRIMARY)
        self._next.setEnabled(False)
        self._next.clicked.connect(self._go)
        back.clicked.connect(self.back_clicked.emit)
        row.addWidget(back); row.addStretch(1); row.addWidget(self._next)

        v.addWidget(title); v.addWidget(hint); v.addWidget(self._input)
        v.addLayout(question_row); v.addWidget(self._status); v.addStretch(1); v.addLayout(row)

        # ---- restore any cached draft (or fall back to last motor ID entered)
        cached = session_cache.load(self.base_dir, "motor_id_draft")
        if not cached:
            cached = session_cache.load(self.base_dir, "motor_id_last_used")
        if cached:
            self._input.setText(cached.get("motor_id", ""))
            if cached.get("has_pump"):
                self._pump_yes.setChecked(True)
            bearings = cached.get("bearings")
            if bearings:
                keys = [k for k, _ in BEARING_OPTIONS]
                if bearings in keys:
                    self._bear_combo.setCurrentIndex(keys.index(bearings))
        # ---- autosave to cache as the user types / toggles
        self._input.textChanged.connect(self._autosave)
        self._pump_yes.toggled.connect(self._autosave)
        self._bear_combo.currentIndexChanged.connect(self._autosave)

    def _on_change(self, txt: str):
        try:
            MotorId.parse(txt)
            self._status.setText("")
            self._next.setEnabled(True)
        except ValueError:
            self._status.setText("Enter DDMMYYYY#N (e.g. 09072026#1)")
            self._next.setEnabled(False)

    def _enter_pressed(self):
        if self._next.isEnabled():
            self._go()

    def _go(self):
        try:
            mid = MotorId.parse(self._input.text())
        except ValueError as e:
            QMessageBox.warning(self, "Bad ID", str(e)); return
        new = is_new_motor(self.base_dir, mid)
        resume = False
        # If the ID was already opened this session (Back→Continue), skip the
        # "Resume?" dialog — the operator is just re-entering the same flow.
        if not new and self._is_in_session(mid.raw):
            resume = True
            new = False
        elif not new:
            mf = MotorFolder(self.base_dir, mid)
            done_all = all(mf._test_done(t) for t in REQUIRED_TESTS)
            mf.close()
            if done_all:
                # Motor already core-complete. Allow the operator to re-open it
                # to (a) run OPTIONAL sub-studies that were skipped (Sub-D, Cycling,
                # Pump), (b) edit values via the checklist click-to-edit, or
                # (c) simply inspect. Not letting them in blocks them from ever
                # fixing anything without hand-editing JSON.
                r = QMessageBox.question(
                    self, "Motor already complete",
                    f"<b>{mid.raw}</b> is already registered and all core tests are done.<br><br>"
                    "Re-open to run optional sub-studies, edit prior values via "
                    "the checklist rows, or re-run individual tests?<br><br>"
                    "(All existing data is preserved — nothing is overwritten "
                    "until you enter a new value for that specific test.)")
                if r != QMessageBox.StandardButton.Yes:
                    return
                resume = True
                self.accepted.emit(mid.raw, resume, self._pump_yes.isChecked(),
                                    self._bear_combo.currentData())
                return
            r = QMessageBox.question(
                self, "Resume?",
                f"{mid.raw} exists but is incomplete.\nResume with thermal re-validation?")
            if r != QMessageBox.StandardButton.Yes:
                return
            resume = True
        has_pump = self._pump_yes.isChecked()
        bearings = self._bear_combo.currentData()
        # Save both draft and last_used. Draft is intentionally NOT cleared so
        # that back-navigation into this screen (or an app restart) shows the
        # last ID the operator was working on.
        payload = {"motor_id": mid.raw, "has_pump": has_pump, "bearings": bearings}
        session_cache.save(self.base_dir, "motor_id_draft", payload)
        session_cache.save(self.base_dir, "motor_id_last_used", payload)
        self.accepted.emit(mid.raw, resume, has_pump, bearings)

    def _autosave(self, *_):
        session_cache.save(self.base_dir, "motor_id_draft", {
            "motor_id": self._input.text(),
            "has_pump": self._pump_yes.isChecked(),
            "bearings": self._bear_combo.currentData(),
        })


_BTN_PRIMARY = (
    "QPushButton { background:#5cb85c; color:#111; font-size:18px; font-weight:700;"
    "  border:none; border-radius:8px; padding:12px 24px;}"
    "QPushButton:disabled { background:#333; color:#666;}"
)
_BTN_MUTED = (
    "QPushButton { background:#333; color:#eee; font-size:16px;"
    "  border:1px solid #555; border-radius:8px; padding:10px 20px;}"
    "QPushButton:hover { background:#3d3d3d;}"
)
