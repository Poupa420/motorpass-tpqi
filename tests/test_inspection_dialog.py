"""PART E5 smoke tests — InspectionDialog constructs, saves, and translates."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PyQt6.QtWidgets")

from PyQt6.QtWidgets import QApplication

from app.inspection import INSPECTION_QUESTIONS, LEGACY_ATTR_MAP, to_ctx_dict
from app.ui.inspection_dialog import InspectionDialog


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_dialog_constructs_and_seeds_defaults(qapp):
    dlg = InspectionDialog(motor_id="TEST01")
    # One QComboBox per categorical question.
    assert len(dlg._combos) == len(INSPECTION_QUESTIONS)
    # Every combo defaults to a value (never blank).
    for combo in dlg._combos.values():
        assert combo.currentText() != ""


def test_dialog_saves_result_and_backfills_legacy_ctx(qapp):
    dlg = InspectionDialog(motor_id="TEST02")
    dlg._op_edit.setText("OP1")
    dlg._combos["hand_spin"].setCurrentText("free")
    dlg._combos["bearing_sound"].setCurrentText("silent")
    dlg._combos["radial_play"].setCurrentText("noticeable")
    dlg._combos["axial_play"].setCurrentText("excessive")
    dlg._combos["centrifugal_switch_click"].setCurrentText("yes")
    dlg._try_save()
    assert dlg.result_obj is not None
    assert dlg.result_obj.all_answered is True

    ctx = to_ctx_dict(dlg.result_obj)
    # Legacy vocabulary (what diagnostics rules match on) applied.
    assert ctx["hand_spin"] == "smooth"
    assert ctx["bearing_sound"] == "quiet"
    assert ctx["radial_play"] == "yes"
    assert ctx["axial_play"] == "yes"
    assert ctx["switch_caps_freshly_serviced"] == "yes"
    # Every attribute in LEGACY_ATTR_MAP is present.
    for _, legacy_attr in LEGACY_ATTR_MAP.items():
        assert legacy_attr in ctx


def test_dialog_refuses_save_when_operator_missing(qapp):
    dlg = InspectionDialog(motor_id="TEST03")
    dlg._op_edit.setText("")
    dlg._try_save()
    assert dlg.result_obj is None  # no result recorded
