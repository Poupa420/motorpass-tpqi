"""D-116: per-unit PZEM calibration gate.

Validity rule, unit-aware fit, cross-unit transfer refusal, and the live
TestScreen refusal (first test in the suite that feeds a sample through
TestScreen.feed_slow).
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict
from datetime import datetime, timedelta

import pytest

from app.config import KKTC_TZ
from app.corrections import CtCalibration, correct_current, fit_unit_calibration, transfer_factor

# The one CT calibration on disk (ct_20260725_1646.json, old burned-out unit).
LEGACY = {"n_loops": 8, "a": 0.8861, "b": 0.0, "dated": "2026-07-25T16:46:01+03:00",
          "clamp_readings": [{"pzem_a": 9.92, "clamp_a": 8.79, "n_loops": 8}]}


def _pts(clamps, n=1, a=1.02, b=0.0, bundle=False):
    """Synthetic truth I_motor = a·(I_raw/N) + b (b = 0 since D-175: no offset); clamp reads I_motor (or N·I_motor on the bundle)."""
    return [{"pzem_a": (c - b) / a * n, "clamp_a": c * n if bundle else c, "n_loops": n}
            for c in clamps]


def _valid(**kw) -> CtCalibration:
    d = dict(n_loops=1, a=1.0, b=0.0, unit_label="PZEM-100A #2", pzem_a_is_raw=True,
             clamp_position="single_conductor", clamp_readings=_pts([0.5, 2.0, 8.0]))
    d.update(kw)
    return CtCalibration(**d)


class TestRefusal:
    def test_legacy_file_is_refused(self):
        assert "old" in CtCalibration(**LEGACY).refusal_reason()

    def test_default_is_refused(self):
        assert CtCalibration().refusal_reason()

    def test_valid(self):
        assert _valid().refusal_reason() is None

    @pytest.mark.parametrize("kw", [dict(unit_label=" "), dict(pzem_a_is_raw=None),
                                    dict(clamp_position="")])
    def test_missing_metadata_refused(self, kw):
        assert _valid(**kw).refusal_reason()

    def test_points_must_be_different_loads(self):
        assert "distinct" in _valid(clamp_readings=_pts([2.0, 2.05, 8.0])).refusal_reason()
        # 2.06 merges into 2.0, but 2.12 is ≥ 0.1 A from the last kept load
        assert _valid(clamp_readings=_pts([2.0, 2.06, 2.12, 8.0])).refusal_reason() is None


class TestFit:
    @pytest.mark.parametrize("n,bundle", [(1, False), (4, False), (4, True)])
    def test_recovers_truth(self, n, bundle):
        pos = "around_loop_bundle" if bundle else "single_conductor"
        a, b = fit_unit_calibration(_pts([0.5, 2.0, 8.0], n=n, bundle=bundle), n, True, pos)
        assert (a, b) == pytest.approx((1.02, 0.0))

    def test_values_typed_per_loop(self):
        pts = [dict(p, pzem_a=p["pzem_a"] / 4) for p in _pts([0.5, 2.0, 8.0], n=4)]
        assert fit_unit_calibration(pts, 4, False, "single_conductor") == pytest.approx((1.02, 0.0))


def _hist(cal):
    return [{"calibration": asdict(cal), "refused": None, "applied_from": "x"}]


class TestTransfer:
    def test_same_unit_rescale_equals_direct_correction(self):
        # D-193: relative dates — fixed ones aged past the 7-day limit (2026-11-01).
        now = datetime.now(KKTC_TZ)
        old = _valid(a=0.95, b=0.02, dated=(now - timedelta(days=2)).isoformat(timespec="seconds"))
        new = _valid(a=1.03, b=-0.01, dated=(now - timedelta(days=1)).isoformat(timespec="seconds"))
        k, _ = transfer_factor(_hist(old), new)
        assert k is not None
        ratio, b_old, b_new = k
        i_csv = correct_current(3.3, old)
        assert ratio * (i_csv - b_old) + b_new == pytest.approx(correct_current(3.3, new))

    def test_never_across_units(self):
        k, why = transfer_factor(_hist(_valid(unit_label="PZEM #1")), _valid(unit_label="PZEM #2"))
        assert k is None and "PZEM #1" in why

    def test_never_on_legacy_or_unrecorded_folder(self):
        sentinel = [{"calibration": None, "applied_from": None,
                     "refused": "pre-D-116 capture — calibration not recorded"}]
        assert transfer_factor(sentinel + _hist(_valid()), _valid())[0] is None
        assert transfer_factor([], _valid())[0] is None

    def test_never_with_refused_current(self):
        assert transfer_factor(_hist(_valid()), CtCalibration(**LEGACY))[0] is None


def test_live_gate_refuses_then_accepts(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox

    from app.storage import MotorFolder, MotorId, Nameplate
    from app.ui.test_screen import TestScreen
    from app.validator import SlowSample

    mf = MotorFolder(tmp_path, MotorId.parse("24102026#7"))
    (mf.base / "raw_noload.csv").write_text("t_s,V,I\n")         # pre-existing capture
    ts = TestScreen(mf, Nameplate.from_dict({}), CtCalibration(**LEGACY))
    warned: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))

    ts._start_noload()
    assert warned and "refused" in warned[0]
    s = SlowSample(V=231.0, I_pzem=16.0, P=3000.0, PF=0.8, HZ=50.0,
                   T_fan=25.0, T_shaft=25.0, T_cable=25.0, TAMB=24.0)
    ts.feed_slow(s)
    assert ts.t_I._value.text().split()[0] == "nan"              # refused, not a number

    good = _valid(n_loops=8)
    ts.set_calibration(good)
    ts.feed_slow(s)
    assert math.isclose(float(ts.t_I._value.text().split()[0]), correct_current(16.0, good),
                        abs_tol=0.005)
    hist = json.loads((mf.base / "calibration_used.json").read_text())["history"]
    assert hist[0]["calibration"] is None                        # sentinel for the old rows
    assert hist[1]["refused"] and hist[2]["refused"] is None
    assert hist[2]["calibration"]["unit_label"] == "PZEM-100A #2"


# ─── smoke-test evaluation on canned firmware output ────────────────────────
def _smoke():
    import importlib.util
    import sys
    from pathlib import Path
    if "hardware_smoke_test" not in sys.modules:   # dataclasses need the module registered
        p = Path(__file__).resolve().parents[1] / "scripts" / "hardware_smoke_test.py"
        spec = importlib.util.spec_from_file_location("hardware_smoke_test", p)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["hardware_smoke_test"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["hardware_smoke_test"]


BOOT = ["Found device at 0x68", "MPU6050 OK", "MPU DLPF set to mode 3",
        "FIRMWARE_BUILD 2026-10-24 D181",
        "FIRMWARE_CAPS DLPF_CONTINUOUS=44Hz DLPF_BURST=94Hz FLOW=off AGES=on"]
VIB = ["V,0,0,0,0.01,-0.02,0.99"] * 300


def _s(v=231.2, i=0.0, hz=50.0):
    return f"S,{v},{i},0.0,0.00,{hz},0,24.5,24.75,25.0,23.9,0,0.00,0"


def _fails(rep):
    return {r.device: r.hint for r in rep.failed()}


def test_smoke_healthy_idle_rig_passes():
    rep = _smoke().evaluate(BOOT, [_s(), "A,640,840,1040,240,440"] + VIB)
    assert _fails(rep) == {}


def test_smoke_dead_pzem_fails_with_physical_hint():
    rep = _smoke().evaluate(BOOT, [_s(v=0.0, hz=0.0), "A,-1,-1,-1,-1,-1"] + VIB)
    f = _fails(rep)
    assert "Mega 5V pin" in f["PZEM Modbus (D-112 ages)"]
    assert "Mains seen by PZEM" in f


def test_smoke_ssr_conducting_when_off_is_danger():
    rep = _smoke().evaluate(BOOT, [_s(i=3.2), "A,640,840,1040,240,440"] + VIB)
    assert "DANGER" in _fails(rep)["Current with SSR OFF"]


def test_smoke_old_flash_and_expect_load():
    m = _smoke()
    old = [ln.replace(" AGES=on", "") for ln in BOOT]
    assert "Firmware build stamp" in _fails(m.evaluate(old, [_s(), "A,1,1,1,1,1"] + VIB))
    idle = [_s(), "A,640,840,1040,240,440"] + VIB
    on = ["# ACK M1", _s(i=2.4), "A,200,300,400,500,600"]
    assert _fails(m.evaluate(BOOT, idle, on, ["# ACK M0"], expect_load=True)) == {}
    assert "Load current with SSR ON" in _fails(
        m.evaluate(BOOT, idle, ["# ACK M1", _s(i=0.0), "A,1,1,1,1,1"], ["# ACK M0"], True))


def test_calibration_dialog_live_points(qapp):
    from PyQt6.QtWidgets import QDialogButtonBox

    from app.ui.calibration_dialog import CalibrationDialog
    from app.validator import AgeSample, SlowSample

    live = {"i": 0.0, "age": 9999}
    def latest():
        s = SlowSample(V=231.0, I_pzem=live["i"], P=0.0, PF=1.0, HZ=50.0,
                       T_fan=25.0, T_shaft=25.0, T_cable=25.0, TAMB=24.0)
        return s, AgeSample(400, live["age"], 400, 400, 400), "2026-10-24T10:00:00.000+03:00", 123
    switched = []
    d = CalibrationDialog(CtCalibration(**LEGACY), latest,
                          lambda: switched.append("M1"), lambda: switched.append("M0"))
    save = d.btns.button(QDialogButtonBox.StandardButton.Save)
    d.ed_unit.setText("PZEM-100A #2")
    d.cb_clamp.setCurrentIndex(1)                       # single_conductor
    assert d.sp_n.value() == 1                          # legacy N=8 not carried to a new unit
    d._add_point()
    assert "not fresh" in d.lbl_status.text() and not d._points
    live["age"] = 300
    for i_raw, clamp in ((0.5, 0.52), (2.0, 2.05), (8.0, 8.17)):
        assert not save.isEnabled()
        live["i"] = i_raw; d.sp_clamp.setValue(clamp); d._add_point()
    assert save.isEnabled() and not d.sp_n.isEnabled()  # N locked once points exist
    cal = d.calibration()
    assert cal.refusal_reason() is None and cal.pzem_a_is_raw is True
    assert cal.clamp_readings[0]["millis"] == 123 and cal.clamp_readings[0]["i_age_ms"] == 300
    d._on(); d.reject()
    assert switched == ["M1", "M0"]                     # closing de-energises what it energised


def test_gate_enforces_the_d54_sanity_rules():
    """D-130: sanity_check's documented 'refuses to start a HOT test' gate was
    never wired; stale / abnormal calibrations still produced outputs."""
    from datetime import datetime, timedelta

    from app.config import CALIB_STALE_DAYS, KKTC_TZ
    old = (datetime.now(KKTC_TZ) - timedelta(days=CALIB_STALE_DAYS + 1, hours=1)).isoformat()
    assert "days old" in _valid(dated=old).refusal_reason()
    assert "slope" in _valid(a=3.0).refusal_reason()
    assert "offset" in _valid(b=0.7).refusal_reason()
    assert _valid().refusal_reason() is None


def test_d147_watchdog_check_needs_a_trip_in_window():
    m = _smoke()
    assert m.watchdog_result([(0.1, "# ACK M1"), (5.2, "# WATCHDOG M0 host silent")]).passed
    assert not m.watchdog_result([(0.1, "# ACK M1")]).passed          # never tripped
    assert not m.watchdog_result([(1.0, "# WATCHDOG M0 host silent")]).passed   # too early


def test_d147_old_d112_flash_is_stale():
    m = _smoke()
    rep = m.evaluate(["FIRMWARE_BUILD 2026-09-12 D112",
                      "FIRMWARE_CAPS DLPF_CONTINUOUS=44Hz DLPF_BURST=94Hz FLOW=off AGES=on"], [])
    assert not next(r for r in rep.results if r.device == "Firmware build stamp").passed
