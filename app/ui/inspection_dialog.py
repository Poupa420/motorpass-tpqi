"""D-90 (PART E5) — Pre-test inspection QDialog.

Wired into the app immediately after nameplate save and BEFORE any power
is applied. Binds mechanically to app.inspection.INSPECTION_QUESTIONS +
NUMERIC_FIELDS, so the operator-facing labels and the data model share
one source of truth (R6).

Delete-and-replace supersedes the mid-test hand_spin popup that used to
fire in test_screen.py. Two write paths for the same data was the R6
violation the PROMPT 1 E5 mandate names explicitly.
"""
from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..inspection import (
    INSPECTION_QUESTIONS,
    NUMERIC_FIELDS,
    InspectionResult,
    build_default_answers,
    build_inspection,
)


class InspectionDialog(QDialog):
    """Modal pre-test operator inspection form."""

    def __init__(self, motor_id: str, parent=None,
                  existing: Optional[dict] = None,
                  operator_id_default: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle("Pre-test operator inspection")
        self.setModal(True)
        self.resize(720, 780)
        self._motor_id = motor_id
        default_answers = build_default_answers()
        if existing:
            defaults = existing.get("answers") or {}
            default_answers.update(defaults)
        self._answers_default: dict = default_answers
        self._numeric_default: dict = (existing.get("numeric") if existing else None) or {}
        self._operator_id_default: str = (
            (existing.get("operator_id") if existing else None) or operator_id_default
        )

        self._combos: dict[str, QComboBox] = {}
        self._numerics: dict[str, QDoubleSpinBox] = {}
        self.result_obj: Optional[InspectionResult] = None

        outer = QVBoxLayout(self)
        outer.addWidget(QLabel(
            "<b>Every question must be answered. `unknown` is a valid answer.</b><br>"
            "This screen replaces the mid-test prompts (D-90 / PART E5). "
            "Motor power is not yet applied."))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body_lay = QVBoxLayout(body)

        # Operator id
        op_gb = QGroupBox("Operator")
        op_form = QFormLayout(op_gb)
        self._op_edit = QLineEdit(self._operator_id_default)
        self._op_edit.setPlaceholderText("your initials or shift ID")
        op_form.addRow("Operator ID", self._op_edit)
        body_lay.addWidget(op_gb)

        # Categorical questions, grouped by category
        by_cat: dict[str, list] = {}
        for q in INSPECTION_QUESTIONS:
            by_cat.setdefault(q[4], []).append(q)
        cat_labels = {
            "mechanical": "Mechanical / bearings",
            "winding":    "Winding / rewind",
            "core":       "Core / stator",
            "starting":   "Starting circuit",
            "assembly":   "Assembly",
        }
        for cat_key, cat_label in cat_labels.items():
            if cat_key not in by_cat:
                continue
            gb = QGroupBox(cat_label)
            form = QFormLayout(gb)
            for key, prompt, options, default, _cat in by_cat[cat_key]:
                combo = QComboBox()
                combo.addItems(list(options))
                current = self._answers_default.get(key, default)
                if current in options:
                    combo.setCurrentText(current)
                self._combos[key] = combo
                form.addRow(prompt, combo)
            body_lay.addWidget(gb)

        # Numeric fields
        num_gb = QGroupBox("Numeric readings")
        num_form = QFormLayout(num_gb)
        for key, prompt, unit in NUMERIC_FIELDS:
            sb = QDoubleSpinBox()
            sb.setDecimals(2)
            sb.setRange(0.0, 10000.0)
            sb.setSuffix(f" {unit}")
            sb.setValue(float(self._numeric_default.get(key, 0.0) or 0.0))
            self._numerics[key] = sb
            num_form.addRow(prompt, sb)
        body_lay.addWidget(num_gb)

        body_lay.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        # Buttons — Save only. No Cancel: the form is mandatory.
        self._status = QLabel("")
        self._status.setStyleSheet("color: #b71c1c;")
        outer.addWidget(self._status)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save)
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setText("Save inspection")
        buttons.accepted.connect(self._try_save)
        outer.addWidget(buttons)

    # ── behaviour ────────────────────────────────────────────────────────
    def _try_save(self) -> None:
        op_id = self._op_edit.text().strip()
        if not op_id:
            self._status.setText("Operator ID is required.")
            return
        answers = {k: cb.currentText() for k, cb in self._combos.items()}
        numeric = {k: sb.value() for k, sb in self._numerics.items() if sb.value() > 0}
        result = build_inspection(
            motor_id=self._motor_id, operator_id=op_id,
            answers=answers, numeric=numeric,
        )
        if not result.all_answered:
            self._status.setText(
                f"Unanswered: {', '.join(result.unanswered_keys)}"
            )
            return
        self.result_obj = result
        self.accept()

    def keyPressEvent(self, ev):  # type: ignore[override]
        # Prevent Escape from dismissing the mandatory form.
        if ev.key() == Qt.Key.Key_Escape:
            self._status.setText("Inspection is mandatory — Save to continue.")
            return
        super().keyPressEvent(ev)

    def closeEvent(self, ev):  # type: ignore[override]
        if self.result_obj is None:
            self._status.setText("Inspection is mandatory — Save to continue.")
            ev.ignore()
            return
        super().closeEvent(ev)
