"""D-136: the engine — not a UI side path — owns "is the motor energised".

Before: Cancel during cold PF left the SSR ON and the capture armed; rows
kept being recorded with a stopped stopwatch (the frozen-t_s rows in motors
#1/#2); zero-current samples (PZEM lag after M1, idle before Start, or the
de-energised motor after a no-load timeout) made the steady detector fire and
stored I_NL = 0.0.
"""
from types import SimpleNamespace

from PyQt6.QtWidgets import QInputDialog, QMessageBox

from app.corrections import CtCalibration
from app.state_machine import Step
from app.storage import MotorFolder, MotorId, Nameplate
from app.validator import SlowSample

CAL = CtCalibration(n_loops=1, a=1.0, b=0.0, unit_label="PZEM-100A #2", pzem_a_is_raw=True,
                    clamp_position="single_conductor",
                    clamp_readings=[{"pzem_a": x, "clamp_a": x, "n_loops": 1} for x in (1, 3, 8)])


def _s(i=0.0):
    return SlowSample(V=230.0, I_pzem=i, P=230.0 * i * 0.3, PF=0.3, HZ=50.0,
                      T_fan=24.5, T_shaft=24.5, T_cable=24.5, TAMB=24.0)


def _screen(tmp_path, monkeypatch):
    from app.ui.test_screen import TestScreen
    calls: list[str] = []
    relays = SimpleNamespace(motor_energise=lambda: calls.append("M1"),
                             motor_deenergise=lambda: calls.append("M0"),
                             all_off=lambda: calls.append("M0") or True)
    for name in ("question",):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: QMessageBox.StandardButton.Yes)
    for name in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: None)
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *a, **k: (0.0, False))
    ts = TestScreen(MotorFolder(tmp_path, MotorId.parse("24102026#7")),
                    Nameplate.from_dict({"i_rated_a": 10.0}), CAL, relays=relays)
    ts.feed_slow(_s())                                # housing at ambient → cold gate can open
    return ts, calls


def test_cancel_pf_de_energises_and_stops_recording(qapp, tmp_path, monkeypatch):
    ts, calls = _screen(tmp_path, monkeypatch)
    ts.engine.jump_to_step(Step.COLD_PF)
    ts._start_cold_pf()
    assert calls == ["M1"] and ts.engine.energised
    for _ in range(5):
        ts.feed_slow(_s(0.0))
    n = len(ts._coldstart_rows)
    ts._cancel_pf()
    assert calls[-1] == "M0" and not ts.engine.energised
    for _ in range(10):
        ts.feed_slow(_s(5.0))                         # motor off: nothing more is a cold-start row
    assert len(ts._coldstart_rows) == n


def test_zero_current_never_becomes_i_nl(qapp, tmp_path, monkeypatch):
    ts, _ = _screen(tmp_path, monkeypatch)
    ts.engine.jump_to_step(Step.HOT_NOLOAD)
    for _ in range(12):
        ts.feed_slow(_s(0.0))                         # idle before Start
    ts._start_noload()
    for _ in range(12):
        ts.feed_slow(_s(0.0))                         # PZEM current register not refreshed yet
    assert ts.engine.ctx.i_nl_a is None
    for k in range(30):
        ts.feed_slow(_s(3.0 + 0.01 * (k % 3)))        # real, steady no-load current
    assert ts.engine.ctx.i_nl_a is not None and 2.9 < ts.engine.ctx.i_nl_a < 3.1


def test_noload_timeout_does_not_capture_the_stopped_motor(qapp, tmp_path, monkeypatch):
    ts, calls = _screen(tmp_path, monkeypatch)
    ts.engine.jump_to_step(Step.HOT_NOLOAD)
    ts._start_noload()
    ts._auto_stop_noload("timeout")
    assert calls[-1] == "M0" and not ts.engine.energised
    for _ in range(15):
        ts.feed_slow(_s(0.0))                         # de-energised motor reads 0 A
    assert ts.engine.ctx.i_nl_a is None


def test_operational_time_up_switches_off_first_and_finishes_once(qapp, tmp_path, monkeypatch):
    """D-137: the waste dialog is modal; Qt timers keep firing inside it. The
    motor used to stay ON behind the dialog and every tick re-entered
    _stop_operational (stacked dialogs, _finish() once per level)."""
    ts, calls = _screen(tmp_path, monkeypatch)
    ts.engine.ctx.r_meas_ohm = 2.0                    # lets the loaded-waste report (and its dialog) run
    ts.engine.jump_to_step(Step.HOT_OPERATIONAL)
    ts._start_operational()
    for k in range(30):
        ts.feed_slow(_s(8.0 + 0.01 * (k % 3)))
    finished: list[int] = []
    monkeypatch.setattr(ts, "_finish", lambda: finished.append(1))
    monkeypatch.setattr(ts, "_auto_refresh_derived_files", lambda **k: None)
    monkeypatch.setattr(ts.engine, "operational_elapsed_s", lambda: 10_000.0)   # time is up

    def modal(*a, **k):                               # a modal runs a nested event loop:
        calls.append("MODAL")
        ts._tick()                                    # the UI timer fires inside it
    monkeypatch.setattr(QMessageBox, "information", modal)
    ts._tick()
    assert "MODAL" in calls and calls.index("M0") < calls.index("MODAL")   # motor off before any dialog
    assert finished == [1]


def test_tick_does_not_claim_energised_before_start(qapp, tmp_path, monkeypatch):
    ts, _ = _screen(tmp_path, monkeypatch)
    ts.engine.jump_to_step(Step.HOT_OPERATIONAL)      # reached, not started
    ts._tick()
    assert "ENERGISED" not in ts.order.text()


def test_held_current_register_is_not_steady_no_load(qapp, tmp_path, monkeypatch):
    """D-141: a frozen PZEM current register (std 0) passed the steady test —
    motor #2's live window would have captured a held 6.54 A (true 9.27 A).
    With the paired D-112 age, a stale current is not fed to the detector."""
    from app.validator import AgeSample
    ts, _ = _screen(tmp_path, monkeypatch)
    ts.engine.jump_to_step(Step.HOT_NOLOAD)
    ts._start_noload()
    for k in range(20):
        ts.feed_slow(_s(6.54), AgeSample(300, 3200 + 200 * k, 300, 300, 300))   # I held > 3 s
    assert ts.engine.ctx.i_nl_a is None
    for k in range(30):
        ts.feed_slow(_s(9.27 + 0.01 * (k % 3)), AgeSample(300, 200 * (k % 5), 300, 300, 300))
    assert ts.engine.ctx.i_nl_a is not None and 9.2 < ts.engine.ctx.i_nl_a < 9.3
