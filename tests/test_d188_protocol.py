"""D-188 (F3 + audit Step 5): one owner for the mandatory test protocol.
Every step the three 2026-10-24 motors went through is required; the TPQI
band is FINAL only when every step is done or skipped with a logged reason."""
import json

from app.protocol import PROTOCOL, band_status, record_skip, step_report
from app.storage import MotorFolder, MotorId

ALL = {"nameplate.json": "{}", "inspection.json": "{}", "expert_grade.json": "{}",
       "raw_resistance.json": "{}", "raw_coldstart.csv": "t", "pi_test.json": "{}",
       "raw_noload.csv": "t", "raw_operational.csv": "t", "cycling_test.json": "{}",
       "installation_test.json": "{}",
       "summary.json": json.dumps({"no_load_rpm_from_tachometer": None})}   # D-201


def _mf(tmp_path, skip=()):
    mf = MotorFolder(tmp_path, MotorId.parse("30102026#1"))
    for n, txt in ALL.items():
        if n not in skip:
            (mf.base / n).write_text(txt)
    return mf


def test_order_matches_the_audited_motors():
    assert [s.key for s in PROTOCOL] == [
        "nameplate", "inspection", "expert_grade", "resistance", "coldstart_pf", "megger",
        "noload", "operational", "cycling", "installation", "pump",       # D-201: no tacho step
        "noload_sweep", "coastdown"]                                        # D-217: new motors only


def test_all_done_is_final(tmp_path):
    st = band_status(_mf(tmp_path), has_pump=False)
    assert st.startswith("FINAL")


def test_missing_step_is_provisional(tmp_path):
    st = band_status(_mf(tmp_path, skip=("cycling_test.json",)), has_pump=False)
    assert st.startswith("PROVISIONAL — INCOMPLETE") and "cycling missing" in st


def test_skip_needs_a_reason_and_is_printed(tmp_path):
    mf = _mf(tmp_path, skip=("cycling_test.json",))
    assert record_skip(mf, "cycling", "   ") is False            # no reason ⇒ not a skip
    assert record_skip(mf, "cycling", "motor overheating, stopped by operator") is True
    st = band_status(mf, has_pump=False)
    assert "INCOMPLETE — cycling skipped: motor overheating, stopped by operator" in st
    assert step_report(mf, has_pump=False)["cycling"]["state"] == "skipped"


def test_pump_step_only_required_with_a_pump(tmp_path):
    mf = _mf(tmp_path)
    assert band_status(mf, has_pump=False).startswith("FINAL")
    assert "pump missing" in band_status(mf, has_pump=True)


def test_completion_status_sees_cycling(tmp_path):
    """F3: _test_done had no 'cycling' key, so no motor could ever complete."""
    mf = _mf(tmp_path)
    assert mf.completion_status(False) != "incomplete"


def test_ui_skip_requires_a_reason(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QInputDialog

    from app.state_machine import Step
    from tests.test_d136_energise_state import _screen
    ts, _ = _screen(tmp_path, monkeypatch)
    ts.engine.jump_to_step(Step.HOT_CYCLING)
    ts._secondary_action()                                   # cancelled (conftest default)
    assert ts.engine.step == Step.HOT_CYCLING                # not skipped
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("pump bench busy", True)))
    ts._secondary_action()
    assert ts.engine.step != Step.HOT_CYCLING
    assert "cycling skipped: pump bench busy" in band_status(ts.mf, has_pump=False)
