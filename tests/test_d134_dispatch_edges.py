"""D-134 / D-135: dispatcher edge cases (black box completeness, reject routing)."""
import csv
from datetime import datetime
from types import SimpleNamespace

from PyQt6.QtWidgets import QMessageBox

from app.config import KKTC_TZ
from app.corrections import CtCalibration

S = "S,230.10,1.234,250.50,0.880,50.00,0.0,25.00,26.00,27.00,24.00,512,0.00,0,0.0000,0.0000"


def _window(tmp_path, lines):
    from app.main import MainWindow
    backend = SimpleNamespace(
        _ser=None, read_line=lambda timeout=0.0: lines.pop(0) if lines else None, is_dead=lambda: False,
        seconds_since_last_line=lambda: float("inf"), is_stale=lambda threshold_s=3.0: True,
        firmware_build=None, firmware_caps=None, dropped_count=lambda: 0, reconnect_count=lambda: 0,
        stop=lambda: None)
    return MainWindow(tmp_path, backend, CtCalibration())


def test_last_unpaired_sample_reaches_the_black_box_on_close(qapp, tmp_path, monkeypatch):   # D-134
    w = _window(tmp_path, [(S, 100)])                 # an S whose A never arrives
    w._drain_serial()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w.close()
    rows = list(csv.reader((tmp_path / "raw" / f"{datetime.now(KKTC_TZ):%Y%m%d}.csv").open()))
    assert len(rows) == 2 and rows[1][1] == "100"


def test_corrupt_age_and_burst_lines_go_to_rejected_log(qapp, tmp_path, monkeypatch):    # D-135
    w = _window(tmp_path, [("A,300,x,500,600,700", 1), ("B,4,0.01,nan_garbage,0.99", 2)])
    w._drain_serial()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w.close()
    rej = (tmp_path / "raw" / "rejected.log").read_text()
    assert "A,300,x,500,600,700" in rej and "nan_garbage" in rej


def test_test_screen_gets_each_sample_with_its_own_ages(qapp, tmp_path, monkeypatch):    # D-141
    w = _window(tmp_path, [(S, 100), ("A,300,1200,300,300,300", 101), (S, 300)])
    got = []
    w.s_test = SimpleNamespace(feed_slow=lambda s, age=None: got.append(age and age.i_age_ms),
                               feed_age=lambda a: None)
    w._drain_serial()
    assert got == [1200]                              # S #1 delivered with ITS A; S #2 still waiting
    w.s_test = None
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w.close()
