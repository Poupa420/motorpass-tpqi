"""D-175: fixes from motor 24102026#1 (first real test). Each test reproduces
the measured failure, not a hypothetical one."""
import math
from types import SimpleNamespace

from app.corrections import fit_clamp_linear
from app.heating_reference import compute_heating_report
from app.inspection import LEGACY_VALUE_MAP

# motor #1's four clamp points (calibration 2026-10-24 14:51–14:53, N = 9)
PTS = [{"pzem_a": p, "clamp_a": c, "n_loops": 9}
       for p, c in ((22.479, 2.52), (34.862, 3.92), (63.266, 7.14), (78.104, 8.89))]


def test_calibration_has_no_offset_and_idle_is_not_negative():
    a, b = fit_clamp_linear(PTS)
    assert b == 0.0
    assert abs(a - sum(p["pzem_a"] / 9 * p["clamp_a"] for p in PTS)
               / sum((p["pzem_a"] / 9) ** 2 for p in PTS)) < 1e-12   # least squares through 0
    assert a * 0.02 / 9 >= 0.0                                         # idle floor 0.02 A raw
    for p in PTS:                                                      # still fits every point
        assert abs(a * p["pzem_a"] / 9 - p["clamp_a"]) < 0.05


def test_short_noload_run_is_not_scaled_into_a_verdict():
    r = compute_heating_report("noload", 23.68, 37.25, 36.75, 35.25, 34.5, 37.0, 37.5, 29.5, 29.5)
    text = " ".join(r.verdicts)
    assert "NOT judged" in text and "within" not in text and "BELOW" not in text


def test_slight_drag_is_not_grinding():
    assert LEGACY_VALUE_MAP["hand_spin"]["slight_drag"] != "grinding"


def _screen_stub(rows_log):
    from app.ui.test_screen import TestScreen
    st = SimpleNamespace(
        mf=SimpleNamespace(log=rows_log.append, write_json=lambda *a, **k: rows_log.append(("json", a[0], a[1]))),
        engine=SimpleNamespace(ctx=SimpleNamespace(r_meas_ohm=2.2)),
        nameplate=SimpleNamespace(i_rated_a=10.0, p_rated_kw=1.5, has_pump=True),
        _coupled=True,   # the RETIRED coupled path (D-208) is still exercised here as legacy code
        _median=TestScreen._median, _r_cold_temp=lambda: None)
    return TestScreen._write_noload_waste_from_rows, st


def test_noload_waste_ignores_motor_off_rows():
    """Motor #1: tail rows were motor-OFF after a watchdog cut → 0.2 W 'constant loss'."""
    fn, st = _screen_stub(log := [])
    on = [[t, 229.4, 8.93, 416.7, 0.20, 37, 36, 37, "steady"] for t in range(10)]
    off = [[t, 232.5, -0.058, 0.16, float("nan"), 37, 36, 37, "settling"] for t in range(30)]
    fn(st, on + off)
    rep = [x for x in log if isinstance(x, tuple)][0][2]
    assert abs(rep["constant_loss_w"] - 416.7) < 1


def test_noload_waste_refused_without_running_rows():
    fn, st = _screen_stub(log := [])
    fn(st, [[t, 232.5, 0.002, 0.16, float("nan"), 37, 36, 37, "settling"] for t in range(30)])
    assert not [x for x in log if isinstance(x, tuple)]
    assert any("NOT computed" in x for x in log if isinstance(x, str))


def test_watchdog_line_stops_capture(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox

    from app.corrections import CtCalibration
    from app.main import MainWindow
    lines = [("# WATCHDOG M0 host silent", 5000)]
    backend = SimpleNamespace(
        _ser=None, _t0=100.0, read_line=lambda timeout=0.0: lines.pop(0) if lines else None,
        is_dead=lambda: False, seconds_since_last_line=lambda: 0.0,
        is_stale=lambda threshold_s=3.0: False, firmware_build=None, firmware_caps=None,
        dropped_count=lambda: 0, reconnect_count=lambda: 0, stop=lambda: None)
    w = MainWindow(tmp_path, backend, CtCalibration())
    cut = []
    w.s_test = SimpleNamespace(on_firmware_motor_cut=lambda: cut.append(1))
    w.relays.motor_on = True
    try:
        w._drain_serial()
        assert cut == [1] and w.relays.motor_on is False
    finally:
        w.s_test = None
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        w.close()


def test_heartbeat_has_its_own_timer(qapp, tmp_path, monkeypatch):
    """A dialog holding up the serial pump must not stop the watchdog feed."""
    from PyQt6.QtWidgets import QMessageBox

    from app.corrections import CtCalibration
    from app.main import MainWindow
    backend = SimpleNamespace(
        _ser=None, _t0=0.0, read_line=lambda timeout=0.0: None,
        is_dead=lambda: False, seconds_since_last_line=lambda: 0.0,
        is_stale=lambda threshold_s=3.0: False, firmware_build=None, firmware_caps=None,
        dropped_count=lambda: 0, reconnect_count=lambda: 0, stop=lambda: None)
    w = MainWindow(tmp_path, backend, CtCalibration())
    try:
        assert w._beat.isActive() and w._beat is not w._pump
        assert w._beat.interval() <= 1000
    finally:
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        w.close()


def test_feed_slow_never_opens_dialogs_inline():
    """Source check: the three dialog-capable handlers are only reached via _defer."""
    import inspect

    from app.ui.test_screen import TestScreen
    src = inspect.getsource(TestScreen.feed_slow)
    for h in ("_on_pf_captured(", "_on_inl_captured(", "_auto_stop_noload("):
        for line in src.splitlines():
            if h in line:
                assert "_defer(" in line, line
    assert math.isfinite(1.0)
