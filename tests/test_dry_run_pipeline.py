"""D-113 Block 3-A: end-to-end pipeline smoke test.

Runs the whole non-UI plumbing for a fresh motor folder — every JSON
persist path, every derived-file generator, every screen module
import. Cannot click through the UI (headless), but proves the
non-interactive backbone is intact so any bug surfaced at the bench
is a UI-only defect, not a pipeline defect.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication


MOTOR_ID = "16092026#99"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def sandbox(tmp_path: Path):
    (tmp_path / MOTOR_ID).mkdir()
    return tmp_path


@pytest.fixture
def motor_dir(sandbox: Path):
    return sandbox / MOTOR_ID


class TestPipelineSmoke:
    def test_nameplate_json_persists(self, sandbox):
        from app.storage import MotorFolder, MotorId
        mf = MotorFolder(sandbox, MotorId.parse(MOTOR_ID))
        np = {"motor_id": MOTOR_ID, "v_rated_v": 230.0,
              "i_rated_a": 3.0, "hz_rated_hz": 50.0,
              "p_rated_kw": 0.55, "cos_phi_rated": 0.9,
              "insulation_class": "F", "poles": 2,
              "manufacturer": "T", "model": "M5"}
        mf.write_json("nameplate.json", np)
        # MotorFolder writes under {sandbox}/data/{MOTOR_ID}/
        text = (sandbox / "data" / MOTOR_ID / "nameplate.json").read_text()
        r = json.loads(text)
        assert r["motor_id"] == MOTOR_ID

    def test_tpqi_compute_and_persist(self, motor_dir):
        from app.tpqi import compute_tpqi
        r = compute_tpqi(r_meas_ohm=8.0, r_nominal_ohm=8.0,
                          i_nl_a=1.5, i_fl_a=6.0, pf_steady_state=0.85)
        assert 0 <= r.tpqi <= 100 and r.band in ("LOW", "MED", "HIGH")
        (motor_dir / "tpqi.json").write_text(json.dumps({
            "tpqi": r.tpqi, "band": r.band,
            "s_ra": r.s_ra, "s_ic": r.s_ic, "s_pf": r.s_pf,
            "veto_triggered": r.veto_triggered,
            "inputs": {"R_meas_ohm": 8.0, "R_nominal_ohm": 8.0,
                       "I_NL_A": 1.5, "I_FL_A": 6.0, "PF_steady_state": 0.85},
        }))

    def test_uncertainty_mc(self):
        from app.uncertainty import propagate_tpqi_uncertainty_mc, u_pf_pzem
        r = propagate_tpqi_uncertainty_mc(
            r_meas_ohm=8.0, r_nominal_ohm=8.0, i_nl_a=1.5, i_fl_a=6.0,
            pf_steady_state=0.85, u_pf=u_pf_pzem(0.85),
            n_samples=2000, seed=42)
        assert r.tpqi_ci95_low <= r.mean_tpqi <= r.tpqi_ci95_high

    def test_diagnostics_engine(self, motor_dir):
        from app.diagnostics import DiagnosticPrimitives, \
            compute_diagnostics_from_primitives
        p = DiagnosticPrimitives(
            r_ratio=1.0, r_ratio_dev_pct=0.0,
            i_nl_over_i_fl=0.25, pf_steady_state=0.85,
            dT_t_shaft_c=25.0, pi_band="GOOD",
            vib_broadband_rms_g=0.05, hand_spin="smooth")
        r = compute_diagnostics_from_primitives(p)
        (motor_dir / "diagnostics.json").write_text(
            json.dumps({"ranked": [h.as_dict() for h in r.ranked]},
                        default=str))

    def test_every_ui_module_imports(self, qapp):
        for m in (
            "app.main", "app.ui.welcome", "app.ui.motor_id",
            "app.ui.nameplate", "app.ui.test_screen", "app.ui.review",
            "app.ui.inspection_dialog", "app.ui.cooling_wizard",
            "app.ui.liveness_bar", "app.ui.widgets",
            "app.ui.diagnostics_tab", "app.ui.noload_sweep_wizard",
            "app.ui.pump_dialog",
        ):
            __import__(m)

    def test_raw_logger_full_write_read_cycle(self, motor_dir):
        from app.raw_logger import RawLogger, _SLOW_HEADER
        from app.validator import SlowSample, AgeSample, VibSample
        from datetime import datetime
        from app.config import KKTC_TZ
        import csv
        lg = RawLogger(motor_dir)
        s = SlowSample(V=230, I_pzem=3.1, P=459, PF=0.86, HZ=50.0,
                        T_fan=55, T_shaft=42, T_cable=38, TAMB=25, raw_line="")
        a = AgeSample(200, 150, 180, 850, 600, raw_line="")
        v = VibSample(0, 0, 0, 0.98, -0.02, 0.01, raw_line="")
        lg.write_slow(s, millis=100, age=a)
        lg.write_slow(s, millis=200, age=None)
        lg.write_vib(v, millis=100)
        lg.close()
        slow_csv = motor_dir / "raw" / \
            f"{datetime.now(KKTC_TZ).strftime('%Y%m%d')}.csv"
        with slow_csv.open() as f:
            rows = list(csv.reader(f))
        assert rows[0] == _SLOW_HEADER
        assert len(rows[1]) == 16
        assert int(rows[1][11]) == 200
        assert rows[2][11] == ""   # legacy path: empty age columns

    def test_liveness_bar_full_cycle(self, qapp):
        from app.ui.liveness_bar import LivenessStatusBar
        from app.validator import SlowSample, AgeSample
        b = LivenessStatusBar()
        b.set_last_slow(SlowSample(
            V=230, I_pzem=3.1, P=459, PF=0.86, HZ=50.0,
            T_fan=55, T_shaft=42, T_cable=38, TAMB=25, raw_line=""))
        b.set_last_age(AgeSample(200, 150, 180, 850, 600, raw_line=""))
        b._tick()
        assert b._b_pf._value_lbl.text() != "never"
        b._t.stop()

    def test_equation_register_verify_all(self):
        from app.equation_register import verify_all
        rs = verify_all()
        assert len(rs) > 0
        for v in rs:
            assert v.id.startswith("EQ-")

    def test_noload_sweep_runs(self):
        from app.noload_sweep import fit_sweep
        r = fit_sweep(v_rms=[80, 120, 160, 200, 230],
                      i_rms=[0.5, 0.7, 0.9, 1.2, 1.5],
                      p_in_w=[25, 45, 75, 115, 160],
                      r_hot_ohm=8.0)
        if not r.refused:
            assert r.intercept_w is not None

    def test_pump_condition_flow_free(self, motor_dir):
        from app.pump_condition import PumpTestInput, compute_pump_condition
        r = compute_pump_condition(PumpTestInput(
            pump_id=MOTOR_ID,
            pressure_closed_bar=2.2, current_closed_a=4.0,
            pressure_open_bar=1.0, current_open_a=5.5,
            nameplate_shutoff_head_m=22.0))
        assert r.shutoff_head_m > 0
        assert r.efficiency is None

    def test_historical_replay_on_empty_folder(self, motor_dir):
        from app.historical_replay import replay_motor
        r = replay_motor(motor_dir, write=False)
        assert r is not None

    def test_data_integrity_report(self, motor_dir):
        from app.data_integrity import session_continuity_report
        r = session_continuity_report(motor_dir)
        assert r.motor_id == MOTOR_ID

    def test_equation_summary_render(self, motor_dir):
        from app.equation_summary_page import render
        text = render(motor_dir)
        assert isinstance(text, str) and len(text) > 100
        for eq in ("EQ-01", "EQ-04"):
            assert eq in text
