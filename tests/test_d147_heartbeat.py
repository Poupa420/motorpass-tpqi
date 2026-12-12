"""D-147 (P1): the app keeps the firmware's host-silence watchdog fed.

Firmware opens the SSR by itself after 5 s with no line from the PC. The app
must send "H" about once a second from the GUI-thread serial pump — often
enough that a healthy app never trips the watchdog, and from the GUI thread
so a frozen GUI (the D-137 hazard) does stop feeding it."""
from types import SimpleNamespace

from app.relay_control import RelayBus


class _Ser:
    is_open = True

    def __init__(self):
        self.sent: list[bytes] = []

    def write(self, b):
        self.sent.append(b)

    def flush(self):
        pass


def test_heartbeat_is_rate_limited_to_one_per_second(monkeypatch):
    ser = _Ser()
    bus = RelayBus(SimpleNamespace(_ser=ser))
    clock = [100.0]
    monkeypatch.setattr("app.relay_control.time.monotonic", lambda: clock[0])
    for _ in range(50):                       # the pump ticks every ~20 ms
        bus.heartbeat()
        clock[0] += 0.02
    assert ser.sent.count(b"H\n") == 1        # 1 s elapsed → exactly one beat
    clock[0] += 1.0
    bus.heartbeat()
    assert ser.sent.count(b"H\n") == 2


def test_main_pump_sends_the_heartbeat(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox

    from app.corrections import CtCalibration
    from app.main import MainWindow
    ser = _Ser()
    backend = SimpleNamespace(
        _ser=ser, read_line=lambda timeout=0.0: None, is_dead=lambda: False,
        seconds_since_last_line=lambda: 0.0, is_stale=lambda threshold_s=3.0: False,
        firmware_build=None, firmware_caps=None, dropped_count=lambda: 0, reconnect_count=lambda: 0,
        stop=lambda: None)
    w = MainWindow(tmp_path, backend, CtCalibration())
    try:
        w._drain_serial()
        assert b"H\n" in ser.sent
    finally:
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        w.close()
