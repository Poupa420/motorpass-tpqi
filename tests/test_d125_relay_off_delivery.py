"""D-125: an M0 (motor OFF) that cannot be written is never forgotten.

RelayBus dropped M0 silently while the port was closed (e.g. the serial
reader's reconnect window) yet set motor_on = False, so an E-stop in that
window left the SSR ON while the app showed "MOTOR CUT".
"""
from types import SimpleNamespace

from app.relay_control import RelayBus


class FakeSer:
    def __init__(self):
        self.is_open = True
        self.written: list[bytes] = []

    def write(self, b):
        self.written.append(b)

    def flush(self):
        pass


def test_undelivered_off_is_retried_until_delivered():
    backend = SimpleNamespace(_ser=None)               # port closed (reconnecting)
    bus = RelayBus(backend)
    events: list[bool] = []
    bus.on_off_pending_change = events.append

    assert bus.motor_deenergise() is False
    assert bus.off_pending is True
    assert bus.retry_pending() is False                # still closed: no spam, still pending
    assert events == [True]

    backend._ser = FakeSer()                           # port back
    assert bus.retry_pending() is True
    assert backend._ser.written == [b"M0\n"]
    assert bus.off_pending is False and bus.motor_on is False
    assert events == [True, False]


def test_motor_on_only_reflects_delivered_commands():
    backend = SimpleNamespace(_ser=None)
    bus = RelayBus(backend)
    assert bus.motor_energise() is False
    assert bus.motor_on is False                       # M1 never reached the rig
    backend._ser = FakeSer()
    assert bus.motor_energise() is True and bus.motor_on is True
    assert bus.all_off() is True and bus.motor_on is False


def test_mainwindow_alerts_until_off_is_delivered(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox

    from app.corrections import CtCalibration
    from app.main import MainWindow
    backend = SimpleNamespace(
        _ser=None, read_line=lambda timeout=0.0: None, is_dead=lambda: False,
        seconds_since_last_line=lambda: float("inf"), is_stale=lambda threshold_s=3.0: True,
        firmware_build=None, firmware_caps=None, dropped_count=lambda: 0, reconnect_count=lambda: 0,
        stop=lambda: None)
    w = MainWindow(tmp_path, backend, CtCalibration())   # port closed: startup M0 undelivered
    try:
        assert w.relays.off_pending and w._off_alert is not None and w._off_alert.isVisible()
        backend._ser = FakeSer()                          # port back
        w._drain_serial()                                 # serial pump retries M0
        assert [b for b in backend._ser.written if b != b"H\n"] == [b"M0\n"]   # D-147 heartbeats aside
        assert not w.relays.off_pending and w._off_alert is None
    finally:
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        w.close()
