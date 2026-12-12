"""D-155: the DHT22 is removed (TAMB = NaN from firmware D155).

Without a fix the cold gate could never open (ambient NaN → "cannot decide")
and every new motor test was blocked; the heating report used a 25 °C
stand-in. Now the ambient is the operator's room-thermometer entry, stored
with its source in ambient.json; with no entry nothing pretends to know it."""
import json
import math

from PyQt6.QtWidgets import QInputDialog, QMessageBox

from app.corrections import CtCalibration
from app.heating_reference import compute_heating_report
from app.thermal_gate import ThermalGate

CAL = CtCalibration(n_loops=1, a=1.0, b=0.0, unit_label="PZEM-100A #2", pzem_a_is_raw=True,
                    clamp_position="single_conductor",
                    clamp_readings=[{"pzem_a": x, "clamp_a": x, "n_loops": 1} for x in (1, 3, 8)])


def _s(tamb=float("nan")):
    from app.validator import SlowSample
    return SlowSample(V=230.0, I_pzem=0.0, P=0.0, PF=0.0, HZ=50.0,
                      T_fan=24.5, T_shaft=24.6, T_cable=24.4, TAMB=tamb)


def _screen(tmp_path):
    from app.storage import MotorFolder, MotorId, Nameplate
    from app.ui.test_screen import TestScreen
    return TestScreen(MotorFolder(tmp_path, MotorId.parse("24102026#3")),
                      Nameplate.from_dict({"i_rated_a": 10.0}), CAL,
                      relays=type("R", (), {"motor_energise": lambda s: True,
                                            "motor_deenergise": lambda s: True,
                                            "all_off": lambda s: True})())


def test_fresh_gate_knows_nothing():
    g = ThermalGate()
    assert all(math.isnan(t) for t in g._latest_temps) and math.isnan(g._latest_ambient)
    assert g.can_start_cold()[0] is False


def test_entered_ambient_opens_the_cold_gate_and_is_recorded(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("23,5", True))
    ts = _screen(tmp_path)
    ts.feed_slow(_s())                                   # TAMB NaN: gate cannot decide
    assert ts._ambient_now() is None and ts.thermal.can_start_cold()[0] is False
    assert ts._ask_ambient()
    ts.feed_slow(_s())
    assert ts.thermal._latest_ambient == 23.5
    assert ts.thermal.status().is_cold_by_sensor        # 24.6 ≤ 23.5 + 20
    d = json.loads((ts.mf.base / "ambient.json").read_text())
    assert d["entries"][-1]["ambient_c"] == 23.5 and "thermometer" in d["entries"][-1]["source"]
    assert _screen(tmp_path)._ambient_c == 23.5          # resume reloads it


def test_cancelled_entry_blocks_cold_pf(qapp, tmp_path, monkeypatch):
    from app.state_machine import Step
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", False))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    ts = _screen(tmp_path)
    ts.feed_slow(_s())
    ts.engine.jump_to_step(Step.COLD_PF)
    ts._start_cold_pf()
    assert not ts.engine.energised


def test_heating_report_stores_unknown_ambient_as_none():
    r = compute_heating_report("noload", 60.0, 25, 30, 25, 31, 25, 29, None, None)
    assert r.tamb_start_c is None and r.tamb_end_c is None


def _feed(da, temps, n=160, on=False):
    for k in range(n):
        da.feed(0.2 * k, temps, on)


def test_day_ambient_from_probes_at_rest(tmp_path):
    from app.day_ambient import DayAmbient
    da = DayAmbient(tmp_path)
    _feed(da, (24.25, 24.75, 24.5))
    assert da.value() == 24.5
    rec = json.loads(next(tmp_path.glob("*_ambient.json")).read_text())
    assert rec["spread_c"] == 0.5 and "MAX6675" in rec["source"]
    assert DayAmbient(tmp_path).value() == 24.5            # same day: reloaded, not recaptured


def test_day_ambient_refused_when_probes_disagree(tmp_path):
    from app.day_ambient import DayAmbient
    da = DayAmbient(tmp_path)
    _feed(da, (24.0, 31.0, 26.0))                         # warm motor on the bench
    assert da.value() is None
    assert "disagree" in json.loads(next(tmp_path.glob("*_ambient.json")).read_text())["refused_reason"]


def test_day_ambient_refused_after_energise(tmp_path):
    from app.day_ambient import DayAmbient
    da = DayAmbient(tmp_path)
    _feed(da, (24.0, 24.0, 24.0), n=20)
    da.feed(5.0, (24.0, 24.0, 24.0), True)
    assert da.value() is None


def test_screen_uses_day_ambient_before_asking(qapp, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: asked.append(1) or ("", False))
    from app.storage import MotorFolder, MotorId, Nameplate
    from app.ui.test_screen import TestScreen
    ts = TestScreen(MotorFolder(tmp_path, MotorId.parse("24102026#4")),
                    Nameplate.from_dict({"i_rated_a": 10.0}), CAL, day_ambient=lambda: 22.0)
    ts.feed_slow(_s())
    assert ts.thermal._latest_ambient == 22.0 and asked == []
