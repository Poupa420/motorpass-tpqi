"""D-164 (P6): a no-load re-run replaces I_NL; the old value and both runs'
raw rows are kept (each row exactly once)."""
import csv

from PyQt6.QtWidgets import QInputDialog, QMessageBox

from app.corrections import CtCalibration
from app.state_machine import Step
from app.validator import AgeSample, SlowSample

CAL = CtCalibration(n_loops=1, a=1.0, b=0.0, unit_label="PZEM #2", pzem_a_is_raw=True,
                    clamp_position="single_conductor",
                    clamp_readings=[{"pzem_a": x, "clamp_a": x, "n_loops": 1} for x in (1, 3, 8)])
FRESH = AgeSample(100, 100, 100, 100, 100)


def _s(i):
    return SlowSample(V=230.0, I_pzem=i, P=230 * i * 0.3, PF=0.3, HZ=50.0,
                      T_fan=24.5, T_shaft=24.5, T_cable=24.5, TAMB=24.0)


def test_rerun_replaces_inl_and_keeps_everything(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.storage import MotorFolder, MotorId, Nameplate
    from app.ui.test_screen import TestScreen
    for n in ("question",):
        monkeypatch.setattr(QMessageBox, n, lambda *a, **k: QMessageBox.StandardButton.Yes)
    for n in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, n, lambda *a, **k: None)
    monkeypatch.setattr(QInputDialog, "getDouble", lambda *a, **k: (0.0, False))
    relays = SimpleNamespace(motor_energise=lambda: True, motor_deenergise=lambda: True, all_off=lambda: True)
    ts = TestScreen(MotorFolder(tmp_path, MotorId.parse("24102026#5")),
                    Nameplate.from_dict({"i_rated_a": 10.0}), CAL, relays=relays)
    ts.engine.jump_to_step(Step.HOT_NOLOAD)
    for run_i in (3.0, 4.0):
        ts._start_noload()
        for k in range(30):
            ts.feed_slow(_s(run_i + 0.01 * (k % 3)), FRESH)
        ts._stop_noload()
        ts.engine.jump_to_step(Step.HOT_NOLOAD)
    ctx = ts.engine.ctx
    assert 3.95 < ctx.i_nl_a < 4.05                               # the re-run's value
    assert len(ctx.i_nl_history) == 1 and 2.95 < ctx.i_nl_history[0]["i_nl_a"] < 3.05
    rows = list(csv.reader(ts.mf.path("raw_noload.csv").open()))[1:]
    currents = [float(r[2]) for r in rows]
    assert sum(1 for x in currents if x < 3.5) == 30 and sum(1 for x in currents if x > 3.5) == 30
    assert "previous I_NL" in ts.mf.path("session_log.txt").read_text()
