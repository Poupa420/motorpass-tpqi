"""D-197: the Recompute button wrote tpqi.json from its own dict, so the D-192
MC/GUM uncertainty block was dropped. It now uses TestScreen._tpqi_payload()
(one owner, R6) plus calibration_at_compute."""
import json
from types import SimpleNamespace

from PyQt6.QtWidgets import QMessageBox

from app.corrections import CtCalibration
from app.storage import MotorFolder, MotorId, Nameplate
from app.tpqi import compute_tpqi


def test_recompute_keeps_the_uncertainty_block(qapp, tmp_path, monkeypatch):
    from app.main import MainWindow
    from app.ui.test_screen import TestScreen
    mf = MotorFolder(tmp_path, MotorId.parse("24102026#9"))
    backend = SimpleNamespace(
        _ser=None, read_line=lambda timeout=0.0: None, is_dead=lambda: False,
        seconds_since_last_line=lambda: float("inf"), is_stale=lambda threshold_s=3.0: True,
        firmware_build=None, firmware_caps=None, dropped_count=lambda: 0, reconnect_count=lambda: 0,
        stop=lambda: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    w = MainWindow(tmp_path, backend, CtCalibration())
    try:
        s = TestScreen(mf, Nameplate.from_dict({}), CtCalibration())
        w.s_test = s
        monkeypatch.setattr(s.engine, "_recompute_tpqi", lambda: setattr(
            s.engine.ctx, "tpqi", compute_tpqi(2.2, 2.2, 6.0, 8.9, 0.6)))
        w._recompute_from_raw()
        d = json.loads((mf.base / "tpqi.json").read_text())
        assert "monte_carlo" in d["uncertainty"] and "calibration_at_compute" in d
        assert d["tpqi"] == s.engine.ctx.tpqi.tpqi
    finally:
        w.s_test = None
        w.close()


def test_resume_keeps_cycles_and_recompute_keeps_completion_date(qapp, tmp_path):
    from app.cycling_test import CycleSample, compute_cycling
    from app.ui.test_screen import TestScreen
    mf = MotorFolder(tmp_path, MotorId.parse("24102026#9"))
    cyc = compute_cycling([CycleSample(n, None, 0.2, 8.9, 0.2, 30.0, 43.0, 44.0) for n in (1, 2, 3)])
    (mf.base / "cycling_test.json").write_text(json.dumps(cyc.as_dict()))
    (mf.base / "summary.json").write_text(json.dumps({
        "completed_at": "2026-10-24T17:30:21+03:00", "methodology": {"sprint_number": 8},
        "time_source": {"probed_at": "2026-10-24T17:14:01+03:00"}}))
    from app.cycling_test import cycling_result_from_dict
    s = TestScreen(mf, Nameplate.from_dict({}), CtCalibration())
    s.engine.ctx.cycling_result = cycling_result_from_dict(cyc.as_dict())   # the resume path
    assert len(s.engine.ctx.cycling_result.cycles) == 3
    s._write_summary_only()
    d = json.loads((mf.base / "summary.json").read_text())
    assert d["completed_at"] == "2026-10-24T17:30:21+03:00"
    assert d["methodology"] == {"sprint_number": 8}
    assert d["time_source"]["probed_at"].startswith("2026-10-24")
    assert d["recomputed_at"] and len(d["cycling_test"]["cycles"]) == 3
