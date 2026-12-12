"""D-149…D-152: the Sub-Study D and no-load sweep wizards capture live data.

Before: the live sources waited with time.sleep() on the GUI thread — the
thread that writes the daily CSV they tail — so nothing ever arrived; they
re-read the day's history; the cooling ones read a t_s column the daily file
does not have (NaN → int(NaN) crash); the sweep used raw PZEM I/P; the wizard
never switched the motor although its page said it would stop it; ambient,
mass, P_in and R had made-up defaults. These tests drive the real readers
with rows written by a Qt timer on the GUI thread, exactly as in production.
"""
import math

import numpy as np
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox

from app.corrections import CtCalibration
from app.raw_logger import RawLogger
from app.sub_study_d import analyse_cooling_run
from app.ui import cooling_wizard as cw
from app.ui.noload_sweep_wizard import NoLoadSweepWizard, SweepFrame
from app.validator import AgeSample, SlowSample

CAL = CtCalibration(n_loops=2, a=1.0, b=0.0, unit_label="PZEM #2", pzem_a_is_raw=True,
                    clamp_position="single_conductor",
                    clamp_readings=[{"pzem_a": x, "clamp_a": x / 2, "n_loops": 2} for x in (2, 6, 16)])


def _row(T=30.0, tamb=24.0, i=4.0, p=200.0, age=200):
    return (SlowSample(V=230.0, I_pzem=i, P=p, PF=0.3, HZ=50.0, T_fan=T - 1, T_shaft=T,
                       T_cable=T - 2, TAMB=tamb), AgeSample(age, age, age, age, age))


class _Writer:
    """RawLogger rows written by a QTimer on the GUI thread (production path)."""

    def __init__(self, tmp_path, rows, period_ms=40):
        self.lg = RawLogger(tmp_path)
        self.rows, self.k = list(rows), 0
        self.t = QTimer(); self.t.setInterval(period_ms); self.t.timeout.connect(self._one)

    def _one(self):
        if self.k < len(self.rows):
            s, a = self.rows[self.k]
            self.lg.write_slow(s, 1000 + 200 * self.k, a)
            self.k += 1

    @property
    def path(self):
        return self.lg._slow_path(__import__("datetime").datetime.now(
            __import__("app.config", fromlist=["KKTC_TZ"]).KKTC_TZ).date())


def test_tail_yields_only_new_complete_rows(tmp_path):
    p = tmp_path / "d.csv"
    p.write_bytes(b"a,b\n1,old\n2,old\n")
    steps = iter([b"3,new\n4,ha", b"lf\n", b""])

    def wait(_s):
        with p.open("ab") as f:
            f.write(next(steps, b""))
    rows = list(cw.tail_daily_csv(p, 0.5, 0.01, wait=wait))
    assert rows == [{"a": "3", "b": "new"}, {"a": "4", "b": "half"}]   # no history, no half line


def test_live_source_sees_rows_written_by_the_gui_thread(qapp, tmp_path):
    hist = RawLogger(tmp_path)
    for k in range(3):                                # an earlier motor's rows today
        s, a = _row(T=80.0); hist.write_slow(s, k, a)
    hist.close()
    w = _Writer(tmp_path, [_row(T=30.0 + k) for k in range(20)])
    w.t.start()
    src = cw.live_slow_source_from_daily_csv(w.path, CAL, poll_s=0.05)
    frames = []
    for f in src(5, 1000.0):
        frames.append(f)
        if len(frames) == 5:
            break
    w.t.stop(); w.lg.close()
    assert len(frames) == 5                            # time.sleep() gave 0
    assert all(f.T_shaft < 80 for f in frames)         # history not mixed in
    t = [f.t_s for f in frames]
    assert all(math.isfinite(x) for x in t) and t == sorted(t)   # time from millis
    assert frames[0].I == 2.0 and frames[0].P == 100.0           # ÷N_loops, calibrated


def _wizard(tmp_path, src, calls, monkeypatch):
    for n in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, n, lambda *a, **k: calls.append("WARN"))
    return cw.CoolingWizard(tmp_path, "24102026#1", m_motor_kg=None, p_in_w=None,
                            slow_source=src, vib_source=cw.synthetic_vib_source(),
                            energise=lambda: calls.append("M1") or True,
                            de_energise=lambda: calls.append("M0") or True)


def test_cooling_run_switches_motor_and_stores_measured_inputs(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(cw, "DEFAULT_COOLING_MAX_S", 3)
    w = _Writer(tmp_path, [_row(T=30.0 + 0.5 * k) for k in range(60)])
    calls: list[str] = []
    wiz = _wizard(tmp_path, cw.live_slow_source_from_daily_csv(w.path, CAL, poll_s=0.05), calls, monkeypatch)
    w.t.start()
    wiz._run_cooling("unobstructed", 0)
    w.t.stop(); w.lg.close()
    assert calls[0] == "M1" and calls[-1] == "M0"
    run = wiz._cooling_runs[0]
    assert run.t_ambient_c == 24.0                     # the measured TAMB, not 25
    assert wiz._p_in_runs == [100.0]                   # median calibrated PZEM P
    assert run.p_in_thermal_w is None                  # mass unknown → refused, not 15 kg


def test_no_ambient_reading_stores_no_run_and_switches_off(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(cw, "DEFAULT_COOLING_MAX_S", 2)
    w = _Writer(tmp_path, [_row(T=30.0 + k, tamb=float("nan")) for k in range(40)])
    calls: list[str] = []
    wiz = _wizard(tmp_path, cw.live_slow_source_from_daily_csv(w.path, CAL, poll_s=0.05), calls, monkeypatch)
    w.t.start()
    wiz._run_cooling("unobstructed", 0)
    w.t.stop(); w.lg.close()
    assert wiz._cooling_runs == [] and calls.index("M0") < calls.index("WARN")   # off first


def test_rise_limit_switches_the_motor_off_early(qapp, monkeypatch, tmp_path):
    calls: list[str] = []
    src = cw.synthetic_slow_source(P=5000.0, hA=10.0)  # ~0.7 K/s → 105 K in ~3 min
    wiz = _wizard(tmp_path, src, calls, monkeypatch)
    wiz._run_cooling("100pct", 2)
    assert calls[:1] == ["M1"] and calls[-1] == "M0"
    assert wiz._cooling_runs[-1].aborted_at_iec_limit


def test_closing_the_wizard_switches_off(qapp, tmp_path, monkeypatch):
    calls: list[str] = []
    wiz = _wizard(tmp_path, cw.synthetic_slow_source(), calls, monkeypatch)
    assert wiz._motor_on() and calls == ["M1"]
    wiz.reject()
    assert calls == ["M1", "M0"]


def test_undelivered_m1_does_not_start_a_run(qapp, tmp_path, monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: calls.append("WARN"))
    wiz = cw.CoolingWizard(tmp_path, "x", None, None, cw.synthetic_slow_source(),
                           cw.synthetic_vib_source(), energise=lambda: False,
                           de_energise=lambda: calls.append("M0"))
    wiz._run_cooling("unobstructed", 0)
    assert wiz._cooling_runs == [] and "M0" not in calls


def test_corrected_ip_refuses_stale_and_uncalibrated():
    row = {"I_pzem": "8.0", "P": "400", "I_age_ms": "200", "P_age_ms": "200"}
    assert cw.corrected_ip(row, CAL) == (4.0, 200.0)
    assert all(math.isnan(x) for x in cw.corrected_ip({**row, "I_age_ms": "3500", "P_age_ms": "-1"}, CAL))
    assert all(math.isnan(x) for x in cw.corrected_ip(row, CtCalibration()))   # refused cal


def test_mass_unknown_refuses_thermal_power():
    t = np.arange(0, 600, 1.0)
    T = 25 + 40 * (1 - np.exp(-t / 300))
    r = analyse_cooling_run("unobstructed", t, T, 25.0, m_motor_kg=None, p_in_electrical_w=None)
    assert r.p_in_thermal_w is None


def test_sweep_unsteady_step_is_recorded_but_not_fitted(qapp, tmp_path):
    calls: list[str] = []

    def noisy(duration_s):
        for k in range(int(duration_s / 0.2)):
            yield SweepFrame(t_s=0.2 * k, V=200.0, I=3.0 + (0.5 if k % 2 else 0.0), P=200.0)
    wiz = NoLoadSweepWizard(tmp_path, "x", v_ceiling=210.0, v_rated=230.0, r_cold_ohm=2.5,
                            r_cold_temp_c=20.0, insulation_class="F", slow_source=noisy,
                            energise=lambda: calls.append("M1") or True,
                            de_energise=lambda: calls.append("M0") or True, min_hold_s=1, max_dwell_s=3)
    wiz._run_step(0)
    assert wiz._points == [] and len(wiz._rejected) == 1
    assert calls == ["M1"]                             # stays ON between steps
    wiz._run_step(len(wiz._steps) - 1)
    assert calls == ["M1", "M0"]                       # OFF after the last step
