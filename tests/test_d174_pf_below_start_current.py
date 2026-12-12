"""D-174: below the PZEM's 0.02 A starting current its PF is not a
measurement (rig, no motor: PF 0.32…1.00 at I = 0) → stored as NaN."""
import csv
import math
from datetime import datetime
from types import SimpleNamespace

from PyQt6.QtWidgets import QMessageBox

from app.config import KKTC_TZ
from app.corrections import CtCalibration
from app.pzem_usb import PzemFrame, PzemUsbReader

S = "S,0.00,0.000,0.00,0.000,0.00,0.0,24.50,24.75,24.25,nan,nan,0.00,0,0.0,0.0"


def _rows(qapp, tmp_path, monkeypatch, i_raw):
    from app.main import MainWindow
    lines = [(S, 1300)]
    backend = SimpleNamespace(
        _ser=None, _t0=100.0, read_line=lambda timeout=0.0: lines.pop(0) if lines else None,
        is_dead=lambda: False, seconds_since_last_line=lambda: 0.0,
        is_stale=lambda threshold_s=3.0: False, firmware_build=None, firmware_caps=None,
        dropped_count=lambda: 0, reconnect_count=lambda: 0, stop=lambda: None)
    pz = PzemUsbReader("none")
    pz._hist.append(PzemFrame(101.15, 239.0, i_raw, 1.5, 0, 50.0, 0.32, 0, 60.0))
    w = MainWindow(tmp_path, backend, CtCalibration(), pzem=pz)
    try:
        w._drain_serial(); w.raw.close()
        return list(csv.DictReader((tmp_path / "raw" / f"{datetime.now(KKTC_TZ):%Y%m%d}.csv").open()))
    finally:
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        w.close()


def test_pf_nan_without_current(qapp, tmp_path, monkeypatch):
    r = _rows(qapp, tmp_path, monkeypatch, i_raw=0.0)[0]
    assert math.isnan(float(r["PF"])) and float(r["V"]) == 239.0


def test_pf_nan_at_idle_noise_floor(qapp, tmp_path, monkeypatch):
    r = _rows(qapp, tmp_path, monkeypatch, i_raw=0.021)[0]     # measured rig idle floor
    assert math.isnan(float(r["PF"]))


def test_pf_kept_with_current(qapp, tmp_path, monkeypatch):
    r = _rows(qapp, tmp_path, monkeypatch, i_raw=0.5)[0]
    assert float(r["PF"]) == 0.32
