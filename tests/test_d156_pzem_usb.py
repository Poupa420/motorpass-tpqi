"""D-156: PZEM on its own USB cable; frames merged into the S stream by time.

The S row must carry the PZEM frame that existed when that S line was
RECEIVED (same PC monotonic clock), with that frame's true age — never a
frame from the future, never a held value older than 3 s, never zeros."""
import csv
import math
import struct
from datetime import datetime
from types import SimpleNamespace

from PyQt6.QtWidgets import QMessageBox

from app.config import KKTC_TZ
from app.corrections import CtCalibration
from app.pzem_usb import PzemFrame, PzemUsbReader, crc16, parse_reply


def _reply(v=2388, i=1234, p=567, hz=500, pf=34):
    body = bytes([0xF8, 0x04, 20]) + struct.pack(">10H", v, i & 0xFFFF, i >> 16, p & 0xFFFF, p >> 16,
                                                 3, 0, hz, pf, 0)
    c = crc16(body)
    return body + bytes([c & 0xFF, c >> 8])


def test_parse_valid_frame_and_reject_corruption():
    f = parse_reply(_reply(), 10.0, 60.0)
    assert (f.V, f.I, f.P, f.HZ, f.PF) == (238.8, 1.234, 56.7, 50.0, 0.34)
    bad = bytearray(_reply()); bad[5] ^= 0x10                 # one flipped bit
    assert parse_reply(bytes(bad), 10.0, 60.0) is None
    assert parse_reply(_reply()[:-1], 10.0, 60.0) is None    # dropped byte


def _frame(t, v=230.0):
    return PzemFrame(t, v, 1.0, 50.0, 0, 50.0, 0.3, 0, 60.0)


def test_frame_at_never_future_never_stale():
    r = PzemUsbReader("none")
    for t in (10.0, 10.2, 10.4):
        r._hist.append(_frame(t, v=200 + t))
    assert r.frame_at(10.3).t_mono == 10.2                   # newest at or before
    assert r.frame_at(9.9) is None                           # nothing existed yet
    assert r.frame_at(13.39) is not None and r.frame_at(13.41) is None   # > 3 s: stale


def test_s_rows_take_the_frame_at_arrival_with_its_age(qapp, tmp_path, monkeypatch):
    from app.main import MainWindow
    lines = [("A,9999,9999,9999,9999,9999", 1300),              # Mega's meaningless ages
             ("S,0.00,0.000,0.00,0.000,0.00,0.0,24.50,24.75,24.25,nan,nan,0.00,0,0.0,0.0", 1300),
             ("S,0.00,0.000,0.00,0.000,0.00,0.0,24.50,24.75,24.25,nan,nan,0.00,0,0.0,0.0", 9000)]
    backend = SimpleNamespace(
        _ser=None, _t0=100.0, read_line=lambda timeout=0.0: lines.pop(0) if lines else None,
        is_dead=lambda: False, seconds_since_last_line=lambda: 0.0,
        is_stale=lambda threshold_s=3.0: False, firmware_build=None, firmware_caps=None,
        dropped_count=lambda: 0, reconnect_count=lambda: 0, stop=lambda: None)
    pz = PzemUsbReader("none")
    pz._hist.append(_frame(101.15, v=238.8))                 # S at 101.3 s → age 150 ms
    pz.frames.put(_frame(101.15, v=238.8))
    w = MainWindow(tmp_path, backend, CtCalibration(), pzem=pz)
    try:
        w._drain_serial()
        w.raw.close()
        d = f"{datetime.now(KKTC_TZ):%Y%m%d}"
        rows = list(csv.DictReader((tmp_path / "raw" / f"{d}.csv").open()))
        r1, r2 = rows[0], rows[1]                            # 1300 ms, then 9000 ms
        assert float(r1["V"]) == 238.8 and r1["I_age_ms"] == "150" and r1["V_age_ms"] == "150"
        assert math.isnan(float(r2["V"])) and r2["I_age_ms"] == "-1"   # 109 s: frame 7.85 s old
        pz_rows = list(csv.DictReader((tmp_path / "raw" / f"{d}_pzem.csv").open()))
        assert len(pz_rows) == 1 and pz_rows[0]["V"] == "238.8"
    finally:
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        w.close()


def test_smoke_merge_replaces_mega_pzem_fields(smoke_module):
    m = smoke_module
    f = _frame(50.0, v=238.8)
    out = m.merge_usb_pzem([(50.1, "A,1,1,1,1,1"),
                            (50.3, "S,0.00,0.000,0.00,0.000,0.00,0.0,24.5,24.7,24.2,nan,nan,0.00,0,0.0,0.0")],
                           lambda t: f)
    assert out[0].startswith("S,238.8,1.0,50.0,0.3,50.0,") and out[1] == "A,300,300,300,300,300"
    assert m.usb_pzem_result(900, 0).passed and not m.usb_pzem_result(50, 50).passed


def test_d160_stream_stats_logged_once_a_minute(qapp, tmp_path, monkeypatch, caplog):
    import logging

    from app.main import MainWindow
    backend = SimpleNamespace(
        _ser=None, _t0=0.0, read_line=lambda timeout=0.0: None, is_dead=lambda: False,
        seconds_since_last_line=lambda: 0.0, is_stale=lambda threshold_s=3.0: False,
        firmware_build=None, firmware_caps=None, dropped_count=lambda: 7, reconnect_count=lambda: 0,
        stop=lambda: None)
    clock = [1000.0]
    monkeypatch.setattr("time.monotonic", lambda: clock[0])
    w = MainWindow(tmp_path, backend, CtCalibration())
    try:
        w._log_stream_stats()                         # baseline
        w._stream_counts.update(S=300, V=6000, P=0)
        clock[0] += 60.0
        with caplog.at_level(logging.INFO, logger="tpqi.serial"):
            w._log_stream_stats()
        msg = next(r.getMessage() for r in caplog.records if "stream stats" in r.getMessage())
        assert "S/s=5.00" in msg and "V/s=100.0" in msg and "dropped=7" in msg
    finally:
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        w.close()
