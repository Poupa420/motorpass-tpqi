"""D-139: Recompute reads per-motor CSV columns by name, not position.

Pre-D-78 folders have t_s,V,I,P,PF,RPM,T1,T2,T3,…; the heating/waste writers
index T_fan/T_shaft/T_cable at 5/6/7 (the post-D-78 capture layout), so
Recompute on a legacy folder read RPM as T_fan, T1 as T_shaft, T2 as T_cable.
"""
import json
from types import SimpleNamespace

from PyQt6.QtWidgets import QMessageBox

from app.corrections import CtCalibration
from app.storage import MotorFolder, MotorId, Nameplate


def test_recompute_heating_on_a_legacy_folder(qapp, tmp_path, monkeypatch):
    from app.main import MainWindow
    from app.ui.test_screen import TestScreen
    mf = MotorFolder(tmp_path, MotorId.parse("23082026#2"))
    rows = [f"{t},230,9.0,800,0.37,0.0,{30 + t / 10},{31 + t / 20},{32 + t / 5},100.0\n" for t in range(0, 241, 10)]
    (mf.base / "raw_operational.csv").write_text("t_s,V,I,P,PF,RPM,T1,T2,T3,SOUND\n" + "".join(rows))
    backend = SimpleNamespace(
        _ser=None, read_line=lambda timeout=0.0: None, is_dead=lambda: False,
        seconds_since_last_line=lambda: float("inf"), is_stale=lambda threshold_s=3.0: True,
        firmware_build=None, firmware_caps=None, dropped_count=lambda: 0, reconnect_count=lambda: 0,
        stop=lambda: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    w = MainWindow(tmp_path, backend, CtCalibration())
    try:
        w.s_test = TestScreen(mf, Nameplate.from_dict({}), CtCalibration())
        w._recompute_from_raw()
        h = json.loads((mf.base / "heating_operational.json").read_text())
        assert (h["dT_t_fan_c"], h["dT_t_shaft_c"], h["dT_t_cable_c"]) == (24.0, 12.0, 48.0)   # T1/T2/T3, not RPM
    finally:
        w.s_test = None                               # no in-progress-motor quit dialog
        w.close()
