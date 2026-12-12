"""D-193 (audit M3): the two crashes in crash.log.

1. Mega unplugged → SerialException traceback at startup. Now: a clear
   message and exit code 3, no traceback.
2. Cross-validation crashed when a summary had `"sub_b_efficiency": null`
   (or `"tpqi": null`) — `.get(k, {})` returns None for a present-null key.
"""
import json
from types import SimpleNamespace

from PyQt6.QtWidgets import QMessageBox

from app.corrections import CtCalibration


def test_missing_serial_port_exits_cleanly(tmp_path, capsys):
    from app.main import main
    rc = main(["--port", "/dev/does_not_exist_tpqi", "--data-dir", str(tmp_path)])
    assert rc == 3
    out = capsys.readouterr()
    assert "could not open" in (out.out + out.err).lower()


def test_cross_validation_survives_null_sub_b(qapp, tmp_path, monkeypatch):
    from app.main import MainWindow
    for i, (tp, eff) in enumerate([({"tpqi": 50.0}, None), (None, {"eff_combined": 0.6})]):
        d = tmp_path / "data" / f"0{i+1}112026#1"
        d.mkdir(parents=True)
        (d / "summary.json").write_text(json.dumps({"tpqi": tp, "sub_b_efficiency": eff}))
    backend = SimpleNamespace(
        _ser=None, read_line=lambda timeout=0.0: None, is_dead=lambda: False,
        seconds_since_last_line=lambda: float("inf"), is_stale=lambda threshold_s=3.0: True,
        firmware_build=None, firmware_caps=None, dropped_count=lambda: 0, reconnect_count=lambda: 0,
        stop=lambda: None)
    w = MainWindow(tmp_path, backend, CtCalibration())
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    w._open_cross_validation()
    assert shown and "REFUSED — only 0" in shown[0]
