"""D-180: Sub-Study D = bolted vs finger-tight vibration, 3 s settle + 30 s
each. The motor is switched OFF before the phone-dB dialog (it used to run on
while the operator typed, and _tick re-entered the finish inside the modal)."""
from time import monotonic

from PyQt6.QtWidgets import QInputDialog

from app.config import INSTALL_MEASURE_S, INSTALL_SETTLE_S
from app.state_machine import Step
from tests.test_d136_energise_state import _screen


def _installation(tmp_path, monkeypatch):
    ts, calls = _screen(tmp_path, monkeypatch)
    ts.engine.jump_to_step(Step.HOT_INSTALLATION)
    ts._start_installation()
    return ts, calls


def test_spin_up_samples_are_not_vibration_data(qapp, tmp_path, monkeypatch):
    ts, _ = _installation(tmp_path, monkeypatch)
    ts.feed_vib_rms(25.0)                                     # spin-up transient, t ≈ 0
    assert ts._inst_vib_samples == []
    ts._inst_phase_started = monotonic() - INSTALL_SETTLE_S - 0.1
    ts.feed_vib_rms(5.8)
    assert ts._inst_vib_samples == [5.8]


def test_motor_off_before_the_db_dialog_and_no_reentry(qapp, tmp_path, monkeypatch):
    ts, calls = _installation(tmp_path, monkeypatch)
    seen = []

    def fake_get_double(*a, **k):
        seen.append(calls[-1])                                # relay state while the operator types
        ts._tick()                                            # the 1 Hz UI tick fires inside the modal
        return (65.0, True)
    monkeypatch.setattr(QInputDialog, "getDouble", fake_get_double)
    ts._inst_phase_started = monotonic() - INSTALL_SETTLE_S - INSTALL_MEASURE_S - 0.1
    ts._tick()
    assert seen == ["M0"]                                     # OFF first, exactly one dialog
