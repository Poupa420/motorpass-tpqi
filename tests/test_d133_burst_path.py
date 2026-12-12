"""D-133: the 250 Hz burst path works end to end.

Before: the button imported a constant config never defined (ImportError in
the Qt slot → crash.log, nothing on screen), called self.relay (no such
attribute), read mf.base_dir (no such attribute), and main.py dropped every
B line, so no burst sample was ever recorded anywhere.
"""
import csv
import math
from datetime import datetime
from types import SimpleNamespace

from PyQt6.QtWidgets import QMessageBox

from app.config import KKTC_TZ
from app.corrections import CtCalibration
from app.raw_logger import RawLogger
from app.storage import MotorFolder, MotorId, Nameplate
from app.validator import BurstSample


def _burst_rows(n=500, f_hz=48.0):
    return [BurstSample(4 * k, 0.0, 0.0, 1.0 + 0.05 * math.sin(2 * math.pi * f_hz * 0.004 * k)) for k in range(n)]


def test_raw_logger_records_burst_samples(tmp_path):
    lg = RawLogger(tmp_path)
    lg.write_burst(BurstSample(4, 0.01, -0.02, 0.99), 1234)
    lg.close()
    p = tmp_path / "raw" / f"{datetime.now(KKTC_TZ):%Y%m%d}_burst.csv"
    rows = list(csv.reader(p.open()))
    assert rows[0] == ["kktc_time", "millis", "t_ms", "ax", "ay", "az"]
    assert rows[1][1:] == ["1234", "4", "0.01", "-0.02", "0.99"]


def test_dispatcher_routes_burst_lines(qapp, tmp_path, monkeypatch):
    from app.main import MainWindow
    lines = [("B,4,0.0100,-0.0200,0.9900", 50)]
    backend = SimpleNamespace(
        _ser=None, read_line=lambda timeout=0.0: lines.pop() if lines else None, is_dead=lambda: False,
        seconds_since_last_line=lambda: float("inf"), is_stale=lambda threshold_s=3.0: True,
        firmware_build=None, firmware_caps=None, dropped_count=lambda: 0, reconnect_count=lambda: 0,
        stop=lambda: None)
    w = MainWindow(tmp_path, backend, CtCalibration())
    try:
        w._drain_serial()
        w.raw.close()
        p = tmp_path / "raw" / f"{datetime.now(KKTC_TZ):%Y%m%d}_burst.csv"
        assert list(csv.reader(p.open()))[1][1:] == ["50", "4", "0.01", "-0.02", "0.99"]
    finally:
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        w.close()


def test_burst_button_runs_the_fft(qapp, tmp_path, monkeypatch):
    from app.ui.test_screen import TestScreen
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(f"{a[1]}|{a[2]}"))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(f"WARN {a[1]}|{a[2]}"))
    mf = MotorFolder(tmp_path, MotorId.parse("24102026#9"))
    sent: list[str] = []
    ts = TestScreen(mf, Nameplate.from_dict({"speed_rpm": 2880}), CtCalibration(),
                    relays=SimpleNamespace(start_burst=lambda: sent.append("T1")))
    lg = RawLogger(tmp_path)
    for b in _burst_rows(120):                        # an older, shorter burst
        lg.write_burst(b, 1)
    for b in _burst_rows(500):                        # the burst just triggered
        lg.write_burst(b, 2)
    lg.close()
    ts._trigger_burst_fft()
    assert sent == ["T1"]
    result = [m for m in shown if m.startswith("Burst FFT result")]
    assert result and "Samples: 500" in result[0], shown
