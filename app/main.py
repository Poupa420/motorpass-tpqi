"""Entry point.

Usage:
    python -m app.main --port COM3                    # Windows
    python -m app.main --port /dev/ttyACM0            # Linux
    python -m app.main --data-dir "D:/tpqi_workshop"  # custom base folder
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QStackedWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
)
from serial import SerialException

from . import __version__, logging_setup
from .calibration import CalibrationStore
from .config import DEFAULT_DATA_DIR, KKTC_TZ, PZEM_PF_MIN_I_A
from .corrections import CtCalibration, correct_current
from .inspection import to_ctx_dict as _inspection_to_ctx_dict
from .raw_logger import RawLogger
from .relay_control import RelayBus
from .serial_io import make_backend
from .storage import MotorFolder, MotorId, Nameplate
from .ui.inspection_dialog import InspectionDialog
from .ui.motor_id import MotorIdScreen
from .ui.nameplate import NameplateScreen
from .ui.review import ReviewScreen
from .ui.test_screen import TestScreen
from .ui.welcome import WelcomeScreen
from .validator import AgeSample, BurstSample, SlowSample, VibSample, parse_line
from .vibration_metrics import live_window_rms_mm_s

_log = logging.getLogger("tpqi.main")


class MainWindow(QMainWindow):
    def __init__(self, base_dir: Path, backend, calibration: CtCalibration, pzem=None):
        super().__init__()
        self.pzem = pzem        # D-156: PzemUsbReader when the PZEM is on its own USB cable
        self.setWindowTitle(f"TPQI Diagnostic Station · v{__version__}")
        self.resize(1400, 860)
        self.base_dir = base_dir
        self.backend = backend
        self.calibration = calibration
        # D-116: latest S line + its paired A line, for the calibration dialog
        # and clamp reference readings ("the PZEM value at that instant").
        self._last_slow: SlowSample | None = None
        self._last_age: AgeSample | None = None
        self._last_slow_t: str | None = None
        self._last_slow_millis: int | None = None

        self.raw = RawLogger(base_dir)
        from .day_ambient import DayAmbient  # D-155: ambient from the MAX6675s at day start
        self.day_ambient = DayAmbient(Path(base_dir) / "raw")
        self._motor_ever_on = False
        self.relays = RelayBus(backend)
        self.relays.interlock = lambda: self.s_test.interlock_reason() if self.s_test else None  # D-209
        # D-125: an undelivered M0 is retried by the serial pump and shown
        # to the operator until the rig confirms it.
        self._off_alert: QMessageBox | None = None
        self.relays.on_off_pending_change = self._on_off_pending
        # Safety default — the app boots with mains OFF and the test circuit isolated.
        self.relays.all_off()

        # D-113 Block 2: LivenessStatusBar wraps the stack in a
        # VBoxLayout so the bar sits at the bottom of the window,
        # always visible under every screen.
        from PyQt6.QtWidgets import QWidget

        from .ui.liveness_bar import LivenessStatusBar
        _central = QWidget()
        _vl = QVBoxLayout(_central); _vl.setContentsMargins(0,0,0,0); _vl.setSpacing(0)
        self.stack = QStackedWidget()
        _vl.addWidget(self.stack, 1)
        self.liveness_bar = LivenessStatusBar()
        self.liveness_bar.set_backend(backend)
        _vl.addWidget(self.liveness_bar, 0)
        self.setCentralWidget(_central)
        self.s_welcome = WelcomeScreen(base_dir=base_dir); self.stack.addWidget(self.s_welcome)
        self.s_motor_id = MotorIdScreen(
            base_dir,
            is_in_session=lambda mid: mid in self._session_motor_ids,
        )
        self.stack.addWidget(self.s_motor_id)
        # nameplate + test built per motor
        self.s_nameplate: NameplateScreen | None = None
        self.s_test: TestScreen | None = None
        self.s_review: ReviewScreen | None = None
        # Track which motor_id the current in-memory nameplate belongs to, so
        # back-then-Continue with the SAME id reuses the widget (preserves
        # in-memory field state) instead of destroying it + rebuilding.
        self._nameplate_for_motor_id: str | None = None
        # Motor IDs whose folder we created this session — used to suppress the
        # bogus "Resume?" dialog when the operator navigates back to Motor ID
        # and clicks Continue again on the same ID (the folder now exists, but
        # the operator never left the current session).
        self._session_motor_ids: set[str] = set()

        self.s_welcome.start_clicked.connect(self.go_motor_id)
        self.s_motor_id.accepted.connect(self._on_motor_id)
        self.s_motor_id.back_clicked.connect(self.go_welcome)

        # Toolbar
        tb = QToolBar(); self.addToolBar(tb)
        act_review = tb.addAction("Data Review"); act_review.triggered.connect(self._open_review)  # type: ignore[union-attr]
        # D-225: Calibration and Shop-day menus — no command line on shop day.
        def _menu_button(text: str, items: list) -> None:
            btn = QToolButton(); btn.setText(text)
            btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            m = QMenu(btn)
            for label, slot in items:
                m.addAction(label).triggered.connect(slot)  # type: ignore[union-attr]
            btn.setMenu(m); tb.addWidget(btn)
        _menu_button("Calibration ▾", [
            ("CT calibration (kettle + clamp meter)", self._open_calibration),
            ("Meter phase check (run capacitor)", self._open_phase_check)])
        _menu_button("Shop day ▾", [
            ("What is this motor? (retest / after rewind / twin / seeded)", self._open_link_motor),
            ("Set rewind reference → TPQI v2 verdict", self._open_reference),
            ("Seeded-fault result", self._open_seeded_fault),
            ("Energy inputs (hours, rewinds, TL/USD)", self._open_energy_inputs)])
        act_nameplate = tb.addAction("Edit Nameplate")
        act_nameplate.triggered.connect(self._edit_nameplate_of_current)  # type: ignore[union-attr]
        act_recompute = tb.addAction("Recompute from raw")
        act_recompute.triggered.connect(self._recompute_from_raw)  # type: ignore[union-attr]
        act_sub_d = tb.addAction("Sub-Study D wizard")
        act_sub_d.triggered.connect(self._open_sub_study_d_wizard)  # type: ignore[union-attr]
        act_pump = tb.addAction("Pump Test")
        act_pump.triggered.connect(self._open_pump_test_dialog)  # type: ignore[union-attr]
        # D-104 (Prompt 2 item 2): six shelfware modules wired.
        act_noload = tb.addAction("No-load sweep")
        act_noload.triggered.connect(self._open_noload_sweep)  # type: ignore[union-attr]
        act_xval = tb.addAction("Cross-validation")
        act_xval.triggered.connect(self._open_cross_validation)  # type: ignore[union-attr]
        act_eqsum = tb.addAction("Equation summary")
        act_eqsum.triggered.connect(self._write_equation_summary)  # type: ignore[union-attr]
        act_integrity = tb.addAction("Data integrity")
        act_integrity.triggered.connect(self._run_data_integrity)  # type: ignore[union-attr]
        act_replay = tb.addAction("Historical replay")
        act_replay.triggered.connect(self._run_historical_replay)  # type: ignore[union-attr]
        # D-117: clamp-meter reference reading — the independent ground truth.
        act_ref = tb.addAction("Clamp reading (Ctrl+R)")
        act_ref.setShortcut("Ctrl+R")  # type: ignore[union-attr]
        act_ref.triggered.connect(self._log_reference_reading)  # type: ignore[union-attr]
        # D-116: always-visible calibration state — red = electrical outputs refused.
        self._cal_banner = QLabel(); tb.addWidget(self._cal_banner)
        self._refresh_cal_banner()

        # Serial pump — one 20 ms tick pulls every available line
        self._pump = QTimer(self); self._pump.setInterval(20)
        self._pump.timeout.connect(self._drain_serial)
        self._pump.start()
        # D-175: the firmware-watchdog heartbeat has its OWN timer, so nothing
        # that holds up the serial pump can make the firmware cut the motor.
        self._beat = QTimer(self); self._beat.setInterval(250)
        self._beat.timeout.connect(self.relays.heartbeat)
        self._beat.start()

        # rolling vibration buffer for RMS
        self._vib_buf: deque[tuple[float, float, float]] = deque(maxlen=100)

        self._reject_count = 0
        self._fw_log = logging.getLogger("tpqi.firmware")
        self._serial_log = logging.getLogger("tpqi.serial")

        # D-94 (motor #4 forensic): watchdog. Every 2 s check whether the
        # serial reader has received a valid data line recently. If not,
        # log a warning and update a status-bar badge so the operator sees
        # the dead feed instead of stale tiles that look alive.
        self._watchdog_threshold_s = 5.0
        self._watchdog_last_state = "ok"
        self._stream_counts = {"S": 0, "V": 0, "P": 0}   # D-160 throughput log
        self._watchdog = QTimer(self); self._watchdog.setInterval(2000)
        self._watchdog.timeout.connect(self._watchdog_tick)
        self._watchdog.start()
        self.statusBar().showMessage("Serial: waiting for first line…")

    # ---- navigation
    def go_welcome(self):
        self.stack.setCurrentWidget(self.s_welcome)

    def go_motor_id(self):
        self.stack.setCurrentWidget(self.s_motor_id)

    def _on_motor_id(self, motor_id_str: str, resume: bool, has_pump: bool,
                      bearings_condition: str = "unknown"):
        import json
        import logging
        log = logging.getLogger("tpqi.main")
        mid = MotorId.parse(motor_id_str)
        mf = MotorFolder(self.base_dir, mid)
        mf.log(f"Session opened (resume={resume}, has_pump={has_pump}, "
                f"bearings={bearings_condition})")
        # Track that we've opened this motor in-session — used to distinguish
        # a real Resume from Back→Continue on the same ID.
        self._session_motor_ids.add(mid.raw)
        # D-225: a NEW motor is asked once what it is (retest / after rewind / twin / seeded).
        if not resume and not mf.has("retest_of.json") and not mf.has("nameplate.json"):
            from .field_ops import motors as _motors
            if [m for m in _motors(Path(self.base_dir)) if m != mid.raw]:
                from .ui.field_dialogs import LinkMotorDialog
                d = LinkMotorDialog(Path(self.base_dir), mid.raw, self)
                d.exec()
                if d.message:
                    mf.log(f"D-225 link: {d.message}")

        # ── RESUME FAST PATH ──────────────────────────────────────────────
        # If the operator selected Resume AND the nameplate was already saved
        # for this motor, skip the nameplate form entirely and jump straight
        # to the test screen with the saved nameplate.
        if resume and mf.has("nameplate.json"):
            try:
                data = json.loads((mf.base / "nameplate.json").read_text(encoding="utf-8"))
                # Honour the has_pump value stored on disk (may differ from the
                # radio button the operator clicked just now).
                np = Nameplate.from_dict(data)
                log.info(f"Resume: loaded saved nameplate for {mid.raw}, skipping form")
                # Track that this motor_id owns the current test screen — so
                # the toolbar "Edit Nameplate" action knows which motor to edit
                # even when we skipped the nameplate form via the resume path.
                self._nameplate_for_motor_id = mid.raw
                self._on_nameplate_saved(mf, np, resuming=True)
                return
            except Exception as e:
                log.warning(f"Resume: failed to load nameplate.json — falling back to "
                             f"nameplate form.  Error: {e}")
                # fall through

        # ── REUSE existing nameplate widget if the operator just back-navigated
        # from it (same motor_id) — preserves every in-memory field verbatim.
        if (self.s_nameplate is not None
                and self._nameplate_for_motor_id == mid.raw):
            self.stack.setCurrentWidget(self.s_nameplate)
            return

        # ── NORMAL PATH — build a fresh nameplate form. Dispose any stale one
        # for a different motor first so the widget stack doesn't accumulate.
        if self.s_nameplate is not None:
            self.stack.removeWidget(self.s_nameplate)
            self.s_nameplate.deleteLater()
            self.s_nameplate = None
        self.s_nameplate = NameplateScreen(
            has_pump,
            base_dir=self.base_dir,
            cache_key=f"nameplate_draft_{mid.raw}",
            bearings_condition=bearings_condition,
        )
        self._nameplate_for_motor_id = mid.raw
        self.s_nameplate.saved.connect(lambda np: self._on_nameplate_saved(mf, np))
        self.s_nameplate.back_clicked.connect(self.go_motor_id)
        self.stack.addWidget(self.s_nameplate)
        self.stack.setCurrentWidget(self.s_nameplate)

    def _on_nameplate_saved(self, mf: MotorFolder, np: Nameplate, resuming: bool = False):
        if not resuming:
            mf.write_json("nameplate.json", np.as_dict(), allow_overwrite=True)
            mf.log(f"Nameplate saved — {np.manufacturer} {np.p_rated_kw} kW")
        else:
            mf.log(f"Nameplate loaded from disk (resume path) — {np.manufacturer} "
                    f"{np.p_rated_kw} kW")
        # PART E5 (D-90) — mandatory pre-test inspection before power is applied.
        # If inspection.json already exists on disk (resume path), reuse it; the
        # operator can re-open the dialog from the toolbar if edits are needed.
        # Mid-test hand_spin popup (test_screen._prompt_hand_spin_observations)
        # has been deleted per the R6-one-owner rule.
        ctx_backfill: dict = {}
        existing_ins = None
        if mf.has("inspection.json"):
            import json as _json
            try:
                existing_ins = _json.loads(
                    (mf.base / "inspection.json").read_text(encoding="utf-8"))
                mf.log("Inspection loaded from disk (resume path).")
            except Exception as e:  # noqa: BLE001
                mf.log(f"inspection.json unreadable ({e}); re-collecting.")
                existing_ins = None
        if existing_ins is None:
            dlg = InspectionDialog(motor_id=mf.mid.raw, parent=self,
                                    existing=None)
            dlg.exec()
            if dlg.result_obj is None:
                # Operator forced-closed the mandatory dialog somehow —
                # abort back to welcome rather than start a test on missing data.
                mf.log("Inspection cancelled — returning to welcome.")
                self.go_welcome()
                return
            mf.write_json("inspection.json", dlg.result_obj.as_dict(),
                          allow_overwrite=False)
            mf.log(f"Inspection saved (operator={dlg.result_obj.operator_id}).")
            ctx_backfill = _inspection_to_ctx_dict(dlg.result_obj)
            # D-104: run the inspection cross-check matrix. With no
            # primitives yet (motor hasn't been tested), it will flag
            # only answer-only contradictions; the same check re-fires
            # in test_screen after primitives are populated.
            try:
                from types import SimpleNamespace as _NS

                from .inspection_crosscheck import CROSSCHECK_MATRIX, check_contradictions
                # Empty primitives at this point.
                contras = check_contradictions(dlg.result_obj.answers,
                                                 _NS())
                if contras:
                    lines = [f"  {c.plain}" for c in contras]
                    QMessageBox.information(self, "Inspection cross-check",
                        f"Found {len(contras)} answer-consistency issue(s) "
                        f"(of {len(CROSSCHECK_MATRIX)} signatures):\n"
                        + "\n".join(lines))
                    mf.log(f"Inspection cross-check flagged {len(contras)} issue(s)")
            except Exception as e:  # noqa: BLE001
                mf.log(f"inspection_crosscheck raised {e!r}; continuing.")
        else:
            from .inspection import InspectionResult as _IR
            keep = {"motor_id", "operator_id", "dated", "answers", "numeric",
                    "run_cap_delta_pct", "all_answered", "unanswered_keys"}
            ctx_backfill = _inspection_to_ctx_dict(
                _IR(**{k: v for k, v in existing_ins.items() if k in keep}))
        self.s_test = TestScreen(mf, np, self.calibration,
                                  resuming=resuming, relays=self.relays,
                                  day_ambient=self.day_ambient.value)
        self.s_test.pzem_source = "usb" if self.pzem is not None else "mega"   # D-160
        # Backfill the diagnostic engine primitives from the inspection.
        for attr, val in ctx_backfill.items():
            setattr(self.s_test.engine.ctx, attr, val)
        self.s_test.finished.connect(self._on_test_finished)
        self.stack.addWidget(self.s_test)
        self.stack.setCurrentWidget(self.s_test)

    def _on_test_finished(self):
        # dispose of test screen
        if self.s_test:
            self.stack.removeWidget(self.s_test); self.s_test.deleteLater(); self.s_test = None
        if self.s_nameplate:
            self.stack.removeWidget(self.s_nameplate); self.s_nameplate.deleteLater(); self.s_nameplate = None
        self.go_welcome()

    def _open_sub_study_d_wizard(self):
        """D-180: retired from the toolbar (user decision 2026-10-24). The
        fan-blockage conditions need ≈ 1 thermal time constant each to be
        defensible (≈ 85 min per motor); the bolted / finger-tight comparison
        is the test screen's installation step (3 s settle + 30 s each)."""
        QMessageBox.information(self, "Sub-Study D",
            "Fan-blockage runs are retired (D-180): a short run cannot show the cooling "
            "difference — blocked and open cooling heat at the same initial rate.\n\n"
            "Bolted vs finger-tight vibration is the INSTALLATION step on the test "
            "screen (30 s each).")

    def _open_sub_study_d_wizard_retired(self):
        """PART G (D-81): operator-facing cooling + mounting wizard.

        Live source: tail the daily raw slow-stream + vib CSVs the
        RawLogger is already writing (same pattern as the burst-FFT
        button in TestScreen). Operator physically manages the SSR
        from TestScreen; the wizard analyses the incoming stream.
        """
        if self.s_test is None:
            QMessageBox.information(self, "Open a motor first",
                "Load a motor into the test screen before running "
                "the Sub-Study D wizard — the wizard needs a motor "
                "folder to write sub_study_d.json to.")
            return
        s = self.s_test
        mf = s.mf
        if s.engine.energised:
            QMessageBox.warning(self, "Motor is running",
                "Finish or stop the current test step first — the wizard switches "
                "the motor itself (D-152).")
            return
        # D-151: motor mass from the nameplate class lookup, or None (unknown).
        # No 15 kg / 2800 rpm fallback: P_in_thermal is refused without a mass.
        m_kg: Optional[float] = None
        try:
            from .motor_class_lookups import motor_mass_from_class
            rpm = s.nameplate.speed_rpm
            if rpm and s.nameplate.p_rated_kw:
                poles = 2 if rpm > 2200 else 4 if rpm > 1200 else 6
                _mass = motor_mass_from_class(float(s.nameplate.p_rated_kw), poles)
                m_kg = float(_mass[0]) if isinstance(_mass, tuple) else None
        except Exception:
            _log.exception("motor mass lookup failed — mass unknown")
        # D-151: electrical P_in is MEASURED during each cooling run (PZEM,
        # calibrated); there is no nominal 0.85·P_rated stand-in.
        # Daily raw CSVs the RawLogger writes

        from .ui.cooling_wizard import (
            CoolingWizard,
            live_slow_source_from_daily_csv,
            live_vib_source_from_daily_csv,
        )
        slow_csv = self.raw.current_slow_path     # D-162: today's live file (may be a .2 sibling)
        vib_csv  = self.raw.current_vib_path
        wiz = CoolingWizard(
            motor_dir=mf.base, motor_id=mf.mid.raw,
            m_motor_kg=m_kg, p_in_w=None, ambient_c=s._ambient_now(),
            slow_source=live_slow_source_from_daily_csv(slow_csv, self.calibration),
            vib_source=live_vib_source_from_daily_csv(vib_csv),
            parent=self,
            energise=self.relays.motor_energise, de_energise=self.relays.motor_deenergise,
        )
        wiz.exec()

    def _open_noload_sweep(self) -> None:
        """D-104: no-load V² sweep wizard (PART H). Opens against the
        currently-loaded motor. The sweep collects (V, I, P) rows at
        multiple applied voltages via the operator's variac; the wizard
        stages the operator through each voltage step, waits for
        steady-state (median I stable within 5 % for 10 s), records
        the median, and after ≥ 4 points fits P_in − I²R_hot vs V².
        Writes noload_sweep.json to the motor folder.
        """
        if self.s_test is None:
            QMessageBox.information(self, "Open a motor first",
                "Load a motor into the test screen before running the "
                "no-load sweep — the wizard needs a motor folder to "
                "write noload_sweep.json into.")
            return

        from .ui.noload_sweep_wizard import NoLoadSweepWizard, live_slow_source_from_daily_csv
        slow_csv = self.raw.current_slow_path     # D-162
        if self.s_test.engine.energised:
            QMessageBox.warning(self, "Motor is running",
                "Finish or stop the current test step first — the wizard switches "
                "the motor itself (D-152).")
            return
        if self.s_test._cal_refusal:
            QMessageBox.warning(self, "PZEM not calibrated",
                f"The sweep needs calibrated current and power: {self.s_test._cal_refusal}.")
            return
        # D-210: cold R (+ the temperature it was read at) from raw_resistance.json —
        # the one owner tpqi_v2.cold_r_temp; no lookup / nameplate stand-in (R3).
        import json as _json
        import statistics as _st

        from .noload_sweep import v_ceiling
        from .tpqi_v2 import cold_r_temp
        base = self.s_test.mf.base
        try:
            r_cold = _json.loads((base / "raw_resistance.json").read_text()).get("R_meas_ohm")
        except (OSError, ValueError):
            r_cold = None
        if not r_cold:
            QMessageBox.warning(self, "Winding R unknown",
                "Measure the cold winding resistance first — the sweep subtracts I²R and will not guess R.")
            return
        # R12: ceiling = min(every mains reading, V_rated). Readings: the operator's
        # multimeter at the wall (required) + this motor's direct-mains no-load median.
        mains = []
        try:
            import csv as _csv
            vs = [float(r["V"]) for r in _csv.DictReader((base / "raw_noload.csv").open())
                  if r.get("V") not in (None, "", "nan")]
            if vs:
                mains.append(_st.median(vs))
        except (OSError, ValueError, KeyError):
            pass
        v_wall, ok = QInputDialog.getDouble(self, "Mains voltage (multimeter)",
            "Multimeter reading at the wall socket, V (the sweep never goes above it):", 230.0, 150.0, 260.0, 1)
        if not ok:
            return
        mains.append(v_wall)
        npl = self.s_test.nameplate
        ceil_v, ceil_src = v_ceiling(mains, npl.v_rated_v)
        if ceil_v is None:
            QMessageBox.warning(self, "No mains reading", ceil_src)
            return
        ts = self.s_test
        ts.sweep_v_ceiling = ceil_v                       # D-210: checked on every sample
        wiz = NoLoadSweepWizard(
            motor_dir=base, motor_id=ts.mf.mid.raw,
            v_ceiling=ceil_v, v_rated=npl.v_rated_v,
            r_cold_ohm=float(r_cold), r_cold_temp_c=cold_r_temp(base),
            insulation_class=npl.insulation_class,
            slow_source=live_slow_source_from_daily_csv(slow_csv, self.calibration),
            ceiling_source=f"{ceil_src}: min of {', '.join(f'{m:.1f}' for m in mains)} V",
            parent=self,
            energise=self.relays.motor_energise, de_energise=self.relays.motor_deenergise,
            trip=ts.trip, tripped=lambda: ts.safety.latched,
        )
        try:
            wiz.exec()
        finally:
            ts.sweep_v_ceiling = None

    def _open_cross_validation(self) -> None:
        """D-104: cross-validation dialog (PART I). Reads TPQI + Sub-B
        eff scores across every motor and reports Kendall τ-b with
        zero-variance guard. Also computes three-way loss decomposition
        for the current motor if noload_sweep.json is present."""
        import json as _json
        from pathlib import Path as _P

        from .cross_validation import rank_correlation, three_way_loss
        root = _P(self.base_dir) / "data"
        pairs_tpqi_effb = []
        motor_labels = []
        for m in sorted(p for p in root.iterdir() if p.is_dir()):
            try:
                summ = _json.loads((m / "summary.json").read_text())
            except Exception:
                continue
            # D-193: a present-but-null key returns None from .get(k, {}).
            tpqi_val = (summ.get("tpqi") or {}).get("tpqi")
            eff_val = (summ.get("sub_b_efficiency") or {}).get("eff_combined")
            if tpqi_val is None or eff_val is None:
                continue
            pairs_tpqi_effb.append((float(tpqi_val), float(eff_val)))
            motor_labels.append(m.name)
        lines = ["Cross-validation (PART I) — reads all motor folders under DATA."]
        if len(pairs_tpqi_effb) < 4:
            lines.append(f"\nKendall τ-b: REFUSED — only {len(pairs_tpqi_effb)} "
                         "TPQI + Sub-B paired motors on disk (need ≥ 4). "
                         "See D-19 — fleet must span multiple quality bands.")
        else:
            a, b = zip(*pairs_tpqi_effb)
            r = rank_correlation(list(a), list(b))
            if r.refused:
                lines.append(f"\nKendall τ-b: {r.refused_reason}")
            else:
                lines.append(f"\nKendall τ-b(TPQI, η) = {r.tau:.3f} "
                             f"(n = {r.n}, p = {r.p_value:.4f})")
                lines.append(f"Motors: {motor_labels}")
        # Three-way loss on current motor if noload_sweep + summary present.
        if self.s_test is not None:
            base = self.s_test.mf.base
            sweep_p = base / "noload_sweep.json"
            summ_p = base / "summary.json"
            if sweep_p.exists() and summ_p.exists():
                sweep = _json.loads(sweep_p.read_text())
                summ = _json.loads(summ_p.read_text())
                p_fw = sweep.get("intercept_w")
                # D-151: the loaded operating point is the measured one in
                # waste_loaded.json (P_in, I, R_hot). The old code read a key
                # nothing writes (always 0.0 W), I_NL as the operating current
                # and a 2.0 Ω default — the result was always meaningless.
                wl_p = base / "waste_loaded.json"
                wl = _json.loads(wl_p.read_text()) if wl_p.exists() else {}
                op = (wl.get("input_power_w"), wl.get("i_a"), wl.get("r_hot_ohm"))
                if p_fw is not None and None in op:
                    lines.append("\nThree-way loss: INSUFFICIENT DATA — no measured loaded "
                                 "operating point (waste_loaded.json: input_power_w, i_a, r_hot_ohm).")
                if p_fw is not None and None not in op:
                    d = three_way_loss(float(op[0]), float(op[1]), float(op[2]), float(p_fw))
                    lines.append(f"\nThree-way loss ({self.s_test.mf.mid.raw}):")
                    lines.append(f"  P_in={d.p_in_electrical_w:.1f} W  "
                                 f"P_stator={d.p_stator_i2r_w:.1f} W  "
                                 f"P_fw={d.p_fw_from_sweep_w:.1f} W")
                    lines.append(f"  P_residual={d.p_residual_w:.1f} W "
                                 f"({d.residual_frac*100:.1f}% of P_in)")
                    lines.append(f"  {d.verdict}")
            else:
                lines.append("\nThree-way loss: SKIPPED — run the no-load "
                             "sweep wizard first (need noload_sweep.json + "
                             "summary.json).")
        QMessageBox.information(self, "Cross-validation", "\n".join(lines))

    def _write_equation_summary(self) -> None:
        """D-104: equation-summary page (PART P). Writes
        equation_summary.md into the current motor folder."""
        if self.s_test is None:
            QMessageBox.information(self, "Open a motor first",
                "Load a motor before generating its equation-summary page.")
            return
        from .equation_summary_page import write_equation_summary_md
        p = write_equation_summary_md(self.s_test.mf.base)
        QMessageBox.information(self, "Equation summary written", str(p))

    def _run_data_integrity(self) -> None:
        """D-104: data-integrity report (PART N). Runs across all
        motor folders and writes data_integrity.md per motor."""
        from pathlib import Path as _P

        from .data_integrity import audit_all
        results = audit_all(_P(self.base_dir) / "data")
        lines = [f"{len(results)} motor(s) audited."]
        for r in results:
            lines.append(f"  [{r.motor_id}] efficiency="
                         f"{r.daily_capture_efficiency_pct}%  "
                         f"gaps={len(r.daily_gaps)}  notes={len(r.notes)}")
        QMessageBox.information(self, "Data integrity", "\n".join(lines))

    def _run_historical_replay(self) -> None:
        """D-104: historical replay (PART J). Regenerates each motor's
        derived JSONs from raw + writes replay_diff.md."""
        from pathlib import Path as _P

        from .historical_replay import replay_all
        results = replay_all(_P(self.base_dir) / "data")
        lines = [f"{len(results)} motor(s) replayed."]
        for r in results:
            if r.ok:
                lines.append(f"  [{r.motor_id}] OK  TPQI "
                             f"{r.old_tpqi.get('tpqi')} → {r.new_tpqi.get('tpqi')}")
            else:
                lines.append(f"  [{r.motor_id}] {r.reason.splitlines()[0]}")
        QMessageBox.information(self, "Historical replay", "\n".join(lines))

    def _open_pump_test_dialog(self) -> None:
        """D-80 + PART O: Pump Test manual entry dialog. Requires an active
        TestScreen so we know which motor folder to write pump_condition.json
        into."""
        if self.s_test is None:
            QMessageBox.information(self, "Open a motor first",
                "Load a motor into the test screen before running "
                "the Pump Test — the dialog needs a motor folder to "
                "write pump_condition.json into.")
            return
        from .ui.pump_dialog import PumpTestDialog
        dlg = PumpTestDialog(self.s_test.mf.base, parent=self,
                              nameplate_shutoff_head_m=None)
        dlg.exec()

    def _log_stream_stats(self) -> None:
        """D-160: once a minute, the app's own per-stream throughput — what
        reached the black box — so a soak or a session can be audited from
        logs/app.log alone (S ≈ 5/s, V ≈ 100/s, PZEM ≈ 5/s expected)."""
        import time as _t
        now = _t.monotonic()
        c = self._stream_counts
        last_t, last = getattr(self, "_stats_last", (now, dict(c)))
        if now - last_t < 60.0:
            if not hasattr(self, "_stats_last"):
                self._stats_last = (now, dict(c))
            return
        el = now - last_t
        rate = {k: (c[k] - last.get(k, 0)) / el for k in c}
        pz = self.pzem
        self._serial_log.info(
            f"stream stats {el:.0f}s: S/s={rate['S']:.2f} V/s={rate['V']:.1f} "
            f"PZEM/s={rate['P']:.2f} dropped={self.backend.dropped_count()} "
            f"rejected={self._reject_count}"
            + (f" pzem_ok={pz.ok} pzem_fail={pz.fail}" if pz is not None else ""))
        self._stats_last = (now, dict(c))

    def _watchdog_tick(self) -> None:
        self._log_stream_stats()
        """D-94: watchdog for serial-stream liveness. Runs every 2 s.
        D-100: also verifies the firmware build banner arrived and
        carries the DLPF-continuous capability. Warns ONCE on first
        tick when the firmware predates the fix — a stale flash means
        every vibration output for this session will be alias-
        contaminated per D-102.
        """
        b = self.backend
        # D-100 one-shot flash check (runs on the first tick after the
        # banner has had a chance to arrive; skipped forever afterwards).
        if not getattr(self, "_flash_check_done", False):
            fw_build = getattr(b, "firmware_build", None) or ""
            fw_caps  = getattr(b, "firmware_caps",  None) or ""
            if fw_build or fw_caps:
                self._flash_check_done = True
                # D-117: any build marker ≥ D100 carries the DLPF fix (the
                # literal "D100" test flagged the correct D112 flash as stale).
                m_build = re.search(r"\bD(\d{2,4})\b", fw_build)
                stale = ((not m_build or int(m_build.group(1)) < 100)
                         or ("DLPF_CONTINUOUS=44Hz" not in fw_caps))
                if stale:
                    QMessageBox.warning(self, "Stale firmware flash",
                        "The connected Arduino reports a firmware build "
                        "that predates the D-100 DLPF fix.\n\n"
                        f"  build: {fw_build or '(none)'}\n"
                        f"  caps:  {fw_caps or '(none)'}\n\n"
                        "Every continuous-stream vibration output from "
                        "this session will be alias-contaminated per "
                        "D-102. Re-flash the firmware before running a "
                        "session on which vibration matters (Sub-Study D, "
                        "band-limited RMS, velocity).")
                else:
                    self.statusBar().showMessage(
                        f"Firmware verified: {fw_build}", 8000)
        # D-113 (Block 1a): serial-dead check — persistent modal, once.
        is_dead = getattr(b, "is_dead", lambda: False)()
        if is_dead and not getattr(self, "_dead_modal_shown", False):
            self._dead_modal_shown = True
            QMessageBox.critical(self, "SERIAL DEAD — Arduino gave up",
                "The serial reader has exhausted its reconnect budget "
                "(200 attempts) and marked itself DEAD.\n\n"
                "This session's data is safe (already written to disk), "
                "but no new samples will arrive until you:\n"
                "  1. Unplug the Arduino USB\n"
                "  2. Wait 5 s\n"
                "  3. Plug USB back in\n"
                "  4. Restart the app\n\n"
                "Root cause hint: PZEM 5V shorted, ground loop, or "
                "USB cable failing. See docs/BENCH_CHECKLIST.md §7.")
        seconds_since = getattr(b, "seconds_since_last_line", lambda: float("inf"))()
        state = "ok"
        if is_dead:
            state = "dead"
            self.statusBar().showMessage(
                "⛔  Serial DEAD — reader gave up. Restart the app.")
        elif seconds_since == float("inf"):
            state = "waiting"
            self.statusBar().showMessage("Serial: no data yet")
        elif seconds_since > self._watchdog_threshold_s:
            state = "stale"
            self.statusBar().showMessage(
                f"⚠  Serial STALE — no valid line for "
                f"{seconds_since:.1f} s. Check USB cable / Arduino power.")
        else:
            self.statusBar().showMessage(
                f"Serial: live ({seconds_since*1000:.0f} ms since last line)")
        # Rising-edge log
        if state != self._watchdog_last_state:
            if state == "stale":
                self._serial_log.warning(
                    f"Watchdog: serial stream stale > "
                    f"{self._watchdog_threshold_s} s")
            elif state == "ok" and self._watchdog_last_state == "stale":
                self._serial_log.info("Watchdog: serial stream recovered")
        self._watchdog_last_state = state

    def _open_review(self):
        if not self.s_review:
            self.s_review = ReviewScreen(self.base_dir)
            self.s_review.back_clicked.connect(self.go_welcome)
            self.stack.addWidget(self.s_review)
        self.stack.setCurrentWidget(self.s_review)

    def _recompute_from_raw(self):
        """Re-derive every JSON output for the currently-loaded motor from its
        raw CSVs + the CURRENT calibration + the CURRENT empirical constants.

        Why this exists: when CT calibration changes (D-05) or when an empirical
        constant is corrected (e.g. D-29 changed r_nominal_empirical from 12/kW
        to 3/kW), any 'final' JSONs written before the change carry stale
        pre-correction values. This action refreshes them so the motor's
        summary.json / waste_*.json / heating_*.json / tpqi.json all reflect
        today's calibration state instead of yesterday's.

        Regenerated files (only if the underlying raw is present):
          • waste_no_load.json      ← from raw_noload.csv
          • waste_loaded.json       ← from raw_operational.csv
          • heating_noload.json     ← from raw_noload.csv
          • heating_operational.json ← from raw_operational.csv
          • tpqi.json               ← from ctx (which was already re-loaded
                                       from raw on the current resume)
          • summary.json            ← re-written with everything above

        raw_* CSVs are NEVER modified — they're the source of truth."""
        if self.s_test is None:
            QMessageBox.information(self, "Open a motor first",
                "Load a motor into the test screen before recomputing.")
            return
        s = self.s_test
        mf = s.mf
        base = mf.base
        # D-116: I/P in the per-motor CSVs are already corrected with the
        # calibration recorded at capture. Rescale only within the same PZEM
        # unit + N_loops; otherwise use them exactly as captured.
        import json as _json

        from .corrections import transfer_factor
        hist_p = mf.path("calibration_used.json")
        hist = (_json.loads(hist_p.read_text(encoding="utf-8"))["history"]
                if hist_p.exists() else [])
        k, k_note = transfer_factor(hist, s.cal)

        def _rescale(rows: list) -> None:
            if k is None:
                return
            ratio, b_old, b_new = k
            for row in rows:
                try:
                    row[2] = f"{ratio * (float(row[2]) - b_old) + b_new:.6f}"   # I column
                    row[3] = f"{ratio * float(row[3]):.6f}"                    # P column
                except (IndexError, ValueError):
                    pass

        r = QMessageBox.question(self, "Recompute from raw",
            f"Recompute all derived JSON files for <b>{mf.mid.raw}</b> using:<br>"
            f" • CT calibration: {'I/P AS CAPTURED — ' if k is None else ''}{k_note}<br>"
            f" • Current empirical constants (see config.py)<br><br>"
            "Raw CSVs are untouched. Existing derived JSONs will be OVERWRITTEN.<br><br>"
            "Continue?")
        if r != QMessageBox.StandardButton.Yes:
            return

        import logging
        log = logging.getLogger("tpqi.recompute")
        rewritten = []

        # --- Reload no-load rows from CSV, apply current CT correction ---
        nl_csv = base / "raw_noload.csv"
        if nl_csv.exists():
            rows = _capture_rows(nl_csv)          # D-139: by column name
            _rescale(rows)
            s._write_heating_report_from_rows("noload", rows)
            s._write_noload_waste_from_rows(rows)
            rewritten += ["heating_noload.json", "waste_no_load.json"]

        # --- Reload operational rows from CSV, apply current CT correction ---
        op_csv = base / "raw_operational.csv"
        if op_csv.exists():
            rows = _capture_rows(op_csv)          # D-139: by column name
            _rescale(rows)
            s._write_heating_report_from_rows("operational", rows)
            s._write_loaded_waste_from_rows(rows)
            rewritten += ["heating_operational.json", "waste_loaded.json"]

        # --- Recompute TPQI from ctx (already loaded during resume) ---
        s.engine._recompute_tpqi()
        if s.engine.ctx.tpqi is not None:
            try:
                # D-197: one owner for tpqi.json content (incl. MC/GUM, D-192).
                mf.write_json("tpqi.json", {
                    **s._tpqi_payload(),
                    "calibration_at_compute": {
                        "a": s.cal.a, "b": s.cal.b, "n_loops": s.cal.n_loops,
                        "dated": s.cal.dated, "unit_label": s.cal.unit_label,
                        "applied_to_rows": k is not None, "note": k_note,
                    },
                }, allow_overwrite=True)
                rewritten.append("tpqi.json")
            except Exception as e:
                log.warning(f"tpqi.json write failed: {e}")

        # --- D-37: Recompute diagnostics engine (ranked hypotheses) ---
        try:
            from .diagnostics import compute_diagnostics
            dr = compute_diagnostics(s.engine.ctx, mf, s.nameplate)
            s.engine.ctx.diagnostics_result = dr
            mf.write_json("diagnostics.json", dr.as_dict(),
                            allow_overwrite=True)
            rewritten.append("diagnostics.json")
        except Exception as e:
            log.warning(f"diagnostics.json write failed: {e}")

        # --- Rewrite summary.json by re-running the finalize helper ---
        try:
            s._write_summary_only()
            rewritten.append("summary.json")
        except AttributeError:
            # Fall back: rerun _finish() would exit the test screen — instead
            # we just log that summary needs a manual re-finish.
            log.warning("summary.json not rewritten — re-Finish the motor to refresh it.")

        mf.log(f"Recompute from raw — regenerated: {', '.join(rewritten)}  "
                f"(CT: {'as captured — ' if k is None else ''}{k_note})")
        QMessageBox.information(self, "Recomputed",
            "Regenerated:<br>" + "<br>".join(f" • {f}" for f in rewritten) +
            f"<br><br>CT: {'I/P as captured — ' if k is None else ''}{k_note}.")

    def _edit_nameplate_of_current(self):
        """Toolbar action — opens the nameplate form for the currently-loaded
        motor with all saved fields prefilled. Save writes back to
        nameplate.json (overwriting) so wire_gauge / R_nominal / capacitor
        values can be corrected AFTER the motor was finalised."""
        import json
        if self.s_test is None or self._nameplate_for_motor_id is None:
            QMessageBox.information(self, "No motor loaded",
                "Open a motor first (Welcome → Start / Data Review → Open).")
            return
        motor_id = self._nameplate_for_motor_id
        mid = MotorId.parse(motor_id)
        mf = MotorFolder(self.base_dir, mid)
        if not mf.has("nameplate.json"):
            QMessageBox.warning(self, "No nameplate on disk",
                f"{motor_id} has no saved nameplate to edit.")
            return
        try:
            data = json.loads((mf.base / "nameplate.json").read_text(encoding="utf-8"))
            np_prev = Nameplate.from_dict(data)
        except Exception as e:
            QMessageBox.critical(self, "Nameplate unreadable", str(e))
            return

        # Build the nameplate form fresh — the widget's session_cache prefill
        # doesn't cover the persistent nameplate.json, so we set fields after
        # constructing it below.
        has_pump = bool(data.get("has_pump"))
        bearings = data.get("bearings_condition", "unknown")
        editor = NameplateScreen(
            has_pump,
            base_dir=self.base_dir,
            cache_key=f"nameplate_edit_{motor_id}",
            bearings_condition=bearings,
        )
        # Prefill the form from the saved nameplate values.
        editor.f_manuf.edit.setText(np_prev.manufacturer or "")
        # Note: `eff_nameplate_pct` is NOT a field on the Nameplate dataclass
        # (see storage.py) — it's a form-only field cached via session_cache.
        # We prefill it separately from the raw JSON dict below.
        for fld, val in ((editor.f_p, np_prev.p_rated_kw),
                          (editor.f_v, np_prev.v_rated_v),
                          (editor.f_i, np_prev.i_rated_a),
                          (editor.f_n, np_prev.speed_rpm),
                          (editor.f_f, np_prev.f_rated_hz),
                          (editor.f_pf, np_prev.pf_nameplate),
                          (editor.f_cap, np_prev.run_cap_uf),
                          (editor.f_cap_meas, np_prev.run_cap_uf_measured),
                          (editor.f_rnom, np_prev.r_nominal_ohm)):
            if val is not None and val != 0:
                fld.edit.setText(f"{val}")
        # Wire gauge: prefer the raw range text ('0.90-1.06') if saved; fall
        # back to the mean value for older nameplates.
        wire_raw = data.get("wire_gauge_mm_raw") or getattr(np_prev, "wire_gauge_mm_raw", None)
        if wire_raw:
            editor.f_wire.edit.setText(str(wire_raw))
        elif np_prev.wire_gauge_mm:
            editor.f_wire.edit.setText(f"{np_prev.wire_gauge_mm}")
        eff = data.get("eff_nameplate_pct")
        if eff is not None and eff != 0:
            editor.f_eff.edit.setText(f"{eff}")
        editor.f_ins.edit.setText(np_prev.insulation_class or "")
        editor.f_duty.edit.setText(np_prev.duty or "")
        na_flags = data.get("na_flags", {}) or {}
        for fld, key in ((editor.f_p, "p_rated_kw"), (editor.f_v, "v_rated_v"),
                          (editor.f_i, "i_rated_a"), (editor.f_n, "speed_rpm"),
                          (editor.f_wire, "wire_gauge_mm"),
                          (editor.f_cap, "run_cap_uf"),
                          (editor.f_eff, "eff_nameplate_pct"),
                          (editor.f_f, "f"), (editor.f_pf, "pf"),
                          (editor.f_ins, "ins"), (editor.f_duty, "duty")):
            if na_flags.get(key):
                fld.na.setChecked(True)

        # Save writes back to nameplate.json; also push the new value into
        # the running TestEngine's context so TPQI recomputes.
        def _on_saved(new_np):
            mf.write_json("nameplate.json", new_np.as_dict(), allow_overwrite=True)
            mf.log(f"Nameplate edited via toolbar: {new_np.manufacturer} "
                    f"{new_np.p_rated_kw} kW  wire={new_np.wire_gauge_mm} mm  "
                    f"R_nom={new_np.r_nominal_ohm} Ω")
            if self.s_test is not None:
                self.s_test.nameplate = new_np
                self.s_test.engine.ctx.r_nominal_ohm = new_np.r_nominal_ohm
                self.s_test.engine.ctx.p_rated_kw = new_np.p_rated_kw      # D-203
                # Set I_FL BEFORE _recompute_tpqi so it uses the new value
                self.s_test.engine.ctx.i_fl_a = new_np.i_rated_a or None
                self.s_test.engine._recompute_tpqi()
                # Auto-refresh derived files with the new nameplate + recomputed TPQI
                self.s_test._auto_refresh_derived_files(
                    reason=f"Nameplate edited: R_nom={new_np.r_nominal_ohm} Ω, "
                           f"I_rated={new_np.i_rated_a} A")
            # Return to test screen
            self.stack.removeWidget(editor); editor.deleteLater()
            self.stack.setCurrentWidget(self.s_test)

        def _on_back():
            self.stack.removeWidget(editor); editor.deleteLater()
            self.stack.setCurrentWidget(self.s_test)

        editor.saved.connect(_on_saved)
        editor.back_clicked.connect(_on_back)
        self.stack.addWidget(editor)
        self.stack.setCurrentWidget(editor)

    def _latest_pzem(self) -> tuple:
        return self._last_slow, self._last_age, self._last_slow_t, self._last_slow_millis

    REF_HEADER = ["kktc_time", "sample_kktc_time", "millis", "step", "clamp_a",
                  "clamp_position", "pzem_i_raw", "i_age_ms", "pzem_i_true", "V", "P_raw",
                  "PF", "cal_unit_label", "cal_n_loops", "cal_a", "cal_b", "cal_refused"]

    def _log_reference_reading(self) -> None:
        """D-117: log a typed clamp-meter reading next to the PZEM value at
        the instant of the click. Unmeasured fields stay empty (R3)."""
        if self.s_test is None:
            QMessageBox.information(self, "Open a motor first",
                "Reference readings are logged into the current motor folder.")
            return
        clicked = datetime.now(KKTC_TZ).isoformat(timespec="milliseconds")
        slow, age, t_sample, millis = self._latest_pzem()   # snapshot before typing
        val, ok = QInputDialog.getDouble(
            self, "Clamp reference reading",
            "Clamp-meter current, jaw around the single motor LIVE lead (A):",
            0.0, 0.0, 100.0, 3)
        if not ok:
            return
        cal = self.calibration
        refused = cal.refusal_reason()
        i_true = "" if slow is None or refused else round(correct_current(slow.I_pzem, cal), 4)
        row = [clicked, t_sample or "", "" if millis is None else millis,
               self.s_test.engine.step.name, val, "single_conductor",
               "" if slow is None else slow.I_pzem, "" if age is None else age.i_age_ms,
               i_true, "" if slow is None else slow.V, "" if slow is None else slow.P,
               "" if slow is None else slow.PF,
               cal.unit_label, cal.n_loops, cal.a, cal.b, refused or ""]
        self.s_test.mf.append_csv("reference_readings.csv", self.REF_HEADER, [row])
        msg = (f"Reference logged: clamp {val:.3f} A vs PZEM "
               f"{i_true if i_true != '' else 'n/a'} A"
               + (f" (I age {age.i_age_ms} ms)" if age is not None else " (no PZEM sample)"))
        self.s_test.mf.log(msg)
        self.statusBar().showMessage(msg, 15000)  # type: ignore[union-attr]

    def _refresh_cal_banner(self) -> None:
        cal = self.calibration
        why = cal.refusal_reason()
        if why:
            self._cal_banner.setText(f"  ELECTRICAL OUTPUTS DISABLED — {why}. Run Calibration.  ")
            self._cal_banner.setStyleSheet(
                "background:#b00020; color:white; font-weight:bold; padding:2px 6px;")
        else:
            self._cal_banner.setText(
                f"  CAL OK · {cal.unit_label} · N={cal.n_loops} · a={cal.a:.4f} b={cal.b:+.3f} · "
                f"{len(cal.clamp_readings or [])} pts · {cal.dated[:10]}  ")
            self._cal_banner.setStyleSheet("background:#1b5e20; color:white; padding:2px 6px;")

    # ─── D-225 shop-day dialogs (logic in app.field_ops) ───
    def _read_meter_calibrated(self) -> tuple:
        from .config import PZEM_FRESH_AGE_MS
        from .corrections import correct_power
        slow, age, _, _ = self._latest_pzem()
        if slow is None or self.calibration.refusal_reason():
            return None, None, None
        if age is not None and not (0 <= age.i_age_ms <= PZEM_FRESH_AGE_MS):
            return None, None, None
        return slow.V, correct_current(slow.I_pzem, self.calibration), correct_power(slow.P, self.calibration)

    def _open_phase_check(self) -> None:
        from .ui.field_dialogs import PhaseCheckDialog
        if self.s_test is not None:
            QMessageBox.information(self, "Close the motor first",
                "The meter phase check runs with NO motor loaded (go back to the Welcome screen).")
            return
        PhaseCheckDialog(Path(self.base_dir), self._read_meter_calibrated,
                         self.relays.motor_energise, self.relays.motor_deenergise, self).exec()
        self.relays.motor_deenergise()

    def _open_link_motor(self) -> None:
        from .ui.field_dialogs import LinkMotorDialog
        if self.s_test is None:
            QMessageBox.information(self, "Open a motor first", "Open the motor you want to describe.")
            return
        d = LinkMotorDialog(Path(self.base_dir), self.s_test.mf.mid.raw, self)
        d.exec()
        if d.message:
            QMessageBox.information(self, "Recorded", d.message)

    def _open_reference(self) -> None:
        from .ui.field_dialogs import ReferenceDialog
        ReferenceDialog(Path(self.base_dir), self.s_test.mf.mid.raw if self.s_test else None, self).exec()

    def _open_seeded_fault(self) -> None:
        from .ui.field_dialogs import SeededFaultDialog
        SeededFaultDialog(Path(self.base_dir), self).exec()

    def _open_energy_inputs(self) -> None:
        from .ui.field_dialogs import EnergyInputsDialog
        EnergyInputsDialog(Path(self.base_dir), self).exec()

    def _open_calibration(self):
        from .ui.calibration_dialog import CalibrationDialog
        dlg = CalibrationDialog(self.calibration, self._latest_pzem,
                                self.relays.motor_energise, self.relays.motor_deenergise, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new_cal = dlg.calibration()
        path = CalibrationStore(self.base_dir).save_ct(new_cal)
        self.calibration = new_cal
        if self.s_test is not None:
            self.s_test.set_calibration(new_cal)
        self._refresh_cal_banner()
        QMessageBox.information(
            self, "Calibration saved",
            f"{new_cal.unit_label}: N_loops={new_cal.n_loops}  a={new_cal.a:.4f}  "
            f"b={new_cal.b:+.4f}  ({len(new_cal.clamp_readings or [])} points)\n\n"
            f"File: {path}\n\nApplies immediately to new samples.")

    # ---- serial pump
    def _on_off_pending(self, pending: bool) -> None:
        """D-125: M0 could not be written (port closed / reconnecting)."""
        if pending:
            self._off_alert = QMessageBox(
                QMessageBox.Icon.Critical, "MOTOR OFF NOT DELIVERED",
                "The OFF command (M0) could not reach the Arduino — the SSR may still be ON.\n\n"
                "UNPLUG THE MOTOR MAINS NOW.\n\nThe app keeps re-sending M0 and closes this "
                "message when it is delivered.", parent=self)
            self._off_alert.setModal(False)
            self._off_alert.show()
            self.statusBar().showMessage("⛔  M0 NOT DELIVERED — unplug motor mains; retrying…")  # type: ignore[union-attr]
        else:
            if self._off_alert is not None:
                self._off_alert.close()
                self._off_alert = None
            self.statusBar().showMessage("M0 delivered — SSR commanded OFF.", 15000)  # type: ignore[union-attr]

    def _dispatch_slow_usb_pzem(self, sample: SlowSample, millis: int) -> None:
        """D-156: the S line's PZEM fields come from the USB PZEM frame that
        was newest when this S line was RECEIVED (both on the PC monotonic
        clock); the A ages are that frame's true age. No fresh frame → NaN
        and age −1 (R3), never a held value."""
        import dataclasses
        t_s = getattr(self.backend, "_t0", 0.0) + millis / 1000.0
        f = self.pzem.frame_at(t_s)
        if f is None:
            nan = float("nan")
            s2 = dataclasses.replace(sample, V=nan, I_pzem=nan, P=nan, PF=nan, HZ=nan)
            age = AgeSample(-1, -1, -1, -1, -1)
        else:
            # D-174: at the PZEM's current floor its PF is not a measurement
            # (rig, no motor: I 0.020–0.022 A raw, PF 0.32…1.00) → NaN (R3).
            pf = f.PF if f.I >= PZEM_PF_MIN_I_A else float("nan")
            s2 = dataclasses.replace(sample, V=f.V, I_pzem=f.I, P=f.P, PF=pf, HZ=f.HZ)
            a = max(0, int(round(1000.0 * (t_s - f.t_mono))))
            age = AgeSample(a, a, a, a, a)
        self.raw.write_slow(s2, millis, age)
        self._stream_counts["S"] += 1
        self._last_slow, self._last_age = s2, age
        self._last_slow_t = datetime.now(KKTC_TZ).isoformat(timespec="milliseconds")
        self._last_slow_millis = millis
        self._motor_ever_on = self._motor_ever_on or bool(self.relays.motor_on)
        self.day_ambient.feed(millis / 1000.0, (s2.T_fan, s2.T_shaft, s2.T_cable), self._motor_ever_on)
        if hasattr(self, "liveness_bar"):
            self.liveness_bar.set_last_slow(s2)
            self.liveness_bar.set_last_age(age)
        if self.s_test:
            self.s_test.feed_slow(s2, age)
            feed_age = getattr(self.s_test, "feed_age", None)
            if callable(feed_age):
                feed_age(age)

    def _drain_serial(self):
        self.relays.retry_pending()          # D-125: no-op unless an M0 is pending
        self.relays.heartbeat()              # D-147: firmware watchdog feed (≤ 1 Hz)
        if self.pzem is not None:            # D-156: black-box every PZEM frame (R7)
            for f in self.pzem.drain():
                self.raw.write_pzem(f)
                self._stream_counts["P"] += 1
        for _ in range(200):
            got = self.backend.read_line(timeout=0.0)
            if got is None: break
            line, millis = got
            stripped = line.lstrip()
            if not stripped:
                continue
            if stripped.startswith("#"):
                # Firmware comment / ACK / NAK — route to tpqi.firmware logger.
                msg = stripped[2:].strip() if stripped.startswith("# ") else stripped[1:].strip()
                if "WATCHDOG M0" in stripped:            # D-175: firmware cut the motor itself
                    self.relays.motor_on = False
                    self._fw_log.warning(msg)
                    if self.s_test:
                        self.s_test.on_firmware_motor_cut()
                    continue
                if "ERROR" in stripped or "NOT FOUND" in stripped:
                    self._fw_log.warning(msg)
                elif "ACK" not in stripped and "NAK" not in stripped:
                    self._fw_log.info(msg)
                continue
            sample = parse_line(line)
            if sample is None:
                # Non-S/V line that doesn't start with "#": firmware diagnostic
                # text without the "#" prefix (e.g. startup banner lines).
                # Log them rather than polluting rejected.log.
                # D-135: A (ages) and B (burst) are data tags too — a corrupt one
                # belongs in rejected.log, not the firmware banner log.
                if stripped and stripped[0] not in "SVAB0123456789":
                    lvl = (logging.WARNING
                           if ("ERROR" in stripped or "NOT FOUND" in stripped)
                           else logging.INFO)
                    self._fw_log.log(lvl, f"[banner] {stripped}")
                else:
                    self.raw.write_rejected(line, "invalid")
                    self._reject_count += 1
                    if self._reject_count % 100 == 0:
                        self._serial_log.warning(
                            f"{self._reject_count} invalid serial lines rejected "
                            f"this session (last: {stripped[:80]!r})")
                continue
            if isinstance(sample, SlowSample) and sample.t_faults:
                self.raw.write_rejected(stripped, "probe out of range → NaN: " + " ".join(sample.t_faults))
            if isinstance(sample, SlowSample) and self.pzem is not None:
                self._dispatch_slow_usb_pzem(sample, millis)
                continue
            if isinstance(sample, AgeSample) and self.pzem is not None:
                continue            # D-156: Mega has no PZEM; its ages are meaningless
            if isinstance(sample, SlowSample):
                # D-112: D-112 firmware emits an 'A' line IMMEDIATELY after
                # each S. We buffer the S in a 1-slot pending slot, and
                # flush on either (a) the paired A arrives, or (b) another
                # S arrives before the A (legacy firmware / dropped A →
                # flush unpaired with age=None). Never lose data.
                prev = getattr(self, "_pending_slow", None)
                if prev is not None:
                    prev_s, prev_m = prev
                    self.raw.write_slow(prev_s, prev_m)   # unpaired flush
                    self._stream_counts["S"] += 1
                    if self.s_test:
                        self.s_test.feed_slow(prev_s, None)   # legacy firmware / dropped A
                self._pending_slow = (sample, millis)
                self._last_slow, self._last_age = sample, None
                self._motor_ever_on = self._motor_ever_on or bool(self.relays.motor_on)
                self.day_ambient.feed(millis / 1000.0, (sample.T_fan, sample.T_shaft, sample.T_cable),
                                      self._motor_ever_on)
                self._last_slow_t = datetime.now(KKTC_TZ).isoformat(timespec="milliseconds")
                self._last_slow_millis = millis
                # D-113 Block 2: liveness bar
                if hasattr(self, "liveness_bar"):
                    self.liveness_bar.set_last_slow(sample)
                # D-141: the test screen gets this S when its A arrives (same
                # tick), so captures can see each field's real age.
            elif isinstance(sample, AgeSample):
                self._last_age = sample
                pending = getattr(self, "_pending_slow", None)
                if pending is not None:
                    s_prev, m_prev = pending
                    self.raw.write_slow(s_prev, m_prev, sample)
                    self._stream_counts["S"] += 1
                    self._pending_slow = None
                    if self.s_test:
                        self.s_test.feed_slow(s_prev, sample)
                if self.s_test:
                    feed_age = getattr(self.s_test, "feed_age", None)
                    if callable(feed_age):
                        feed_age(sample)
                # D-113 Block 2: liveness bar
                if hasattr(self, "liveness_bar"):
                    self.liveness_bar.set_last_age(sample)
                # A with no pending S → drop silently (firmware race)
            elif isinstance(sample, BurstSample):
                self.raw.write_burst(sample, millis)   # D-133: was silently dropped
            elif isinstance(sample, VibSample):
                self.raw.write_vib(sample, millis)
                self._stream_counts["V"] += 1
                # D-113 Block 2: liveness bar (MPU freshness)
                if hasattr(self, "liveness_bar"):
                    self.liveness_bar.set_last_vib_millis(millis)
                # Compute AC-only RMS on the Support-A (mount) signal.
                # Subtract the mean per axis so the 1 g of gravity on Z is
                # removed — otherwise every reading would show ~9.8 m/s²
                # even at rest.
                self._vib_buf.append((sample.ax2, sample.ay2, sample.az2))
                if len(self._vib_buf) >= 20 and self.s_test:
                    # D-176: None + reason for a frozen / failed MPU, never 0.0
                    rms_mm_s, why = live_window_rms_mm_s(self._vib_buf)
                    self.s_test.feed_vib_rms(rms_mm_s, why)

    def closeEvent(self, ev):
        """Confirm-quit dialog. Saves any in-progress motor first."""
        in_progress = self.s_test is not None
        if in_progress:
            msg = QMessageBox(self)
            msg.setWindowTitle("Quit while a motor is being tested?")
            msg.setIcon(QMessageBox.Icon.Warning)
            msg.setText(
                "<b>A motor is currently being tested.</b><br><br>"
                "If you quit now, everything captured so far will be saved to<br>"
                f"<code>{self.base_dir}/data/{self.s_test.mf.mid.raw}/</code><br>"  # type: ignore[union-attr]
                "and the motor will be marked <b>interrupted</b> (you can "
                "resume it later).<br><br>"
                "Quit?"
            )
            msg.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            msg.button(QMessageBox.StandardButton.No).setText("Stay in the app")  # type: ignore[union-attr]
            msg.button(QMessageBox.StandardButton.Yes).setText("Save & quit")  # type: ignore[union-attr]
            msg.setDefaultButton(QMessageBox.StandardButton.No)
            if msg.exec() != QMessageBox.StandardButton.Yes:
                ev.ignore()
                return
            # Save whatever is in the buffers (calls the same code path as E-STOP)
            try: self.s_test._e_stop()  # type: ignore[union-attr]
            except Exception: pass
        else:
            r = QMessageBox.question(
                self, "Quit?",
                "Quit the TPQI Diagnostic Station?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if r != QMessageBox.StandardButton.Yes:
                ev.ignore()
                return

        # ORDER MATTERS: stop the serial pump BEFORE closing the raw logger,
        # otherwise an in-flight _drain_serial → write_vib() hits a closed file
        # and raises ValueError (see crash.log 2026-07-12).
        try:
            self._pump.stop()
        except Exception:
            pass
        try:
            # Non-negotiable safety step on any close path — motor OFF, isolate.
            self.relays.all_off()
        except Exception:
            pass
        try:
            self.backend.stop()
        except Exception:
            pass
        if self.pzem is not None:
            self.pzem.stop()
        try:
            # D-134: the last S line may still be waiting for its A line —
            # write it unpaired (empty age columns) rather than lose it (R7).
            pending = getattr(self, "_pending_slow", None)
            if pending is not None:
                self.raw.write_slow(*pending)
                self._pending_slow = None
            self.raw.close()
        except Exception:
            pass
        super().closeEvent(ev)


def _capture_rows(path: Path) -> list[list[str]]:
    """D-139: per-motor CSV rows in the in-memory capture layout the report
    writers index by position — [t_s, V, I, P, PF, T_fan, T_shaft, T_cable,
    <rest>] — whatever the file's own layout. Pre-D-78 files carry
    RPM/T1/T2/T3(/SOUND); read positionally, RPM landed in T_fan."""
    import csv
    with path.open(encoding="utf-8", newline="") as fh:
        rdr = csv.reader(fh)
        hdr = [{"T1": "T_fan", "T2": "T_shaft", "T3": "T_cable"}.get(h, h) for h in next(rdr, [])]
        core = ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable"]
        idx = [hdr.index(c) for c in core]
        rest = [i for i, h in enumerate(hdr) if h not in core and h not in ("RPM", "SOUND")]
        return [[row[i] for i in idx + rest] for row in rdr if len(row) == len(hdr)]


def apply_dark_palette(app: QApplication) -> None:
    """Simple dark palette — better default than Qt's stock."""
    p = QPalette()
    p.setColor(QPalette.ColorRole.Window,       QColor(15, 15, 15))
    p.setColor(QPalette.ColorRole.WindowText,   QColor(230, 230, 230))
    p.setColor(QPalette.ColorRole.Base,         QColor(20, 20, 20))
    p.setColor(QPalette.ColorRole.Text,         QColor(230, 230, 230))
    p.setColor(QPalette.ColorRole.Button,       QColor(30, 30, 30))
    p.setColor(QPalette.ColorRole.ButtonText,   QColor(230, 230, 230))
    p.setColor(QPalette.ColorRole.Highlight,    QColor(60, 120, 60))
    app.setPalette(p)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default=None, help="serial port (COM3, /dev/ttyACM0)")
    ap.add_argument("--pzem-port", default=None,
                    help="D-156: the PZEM's own USB-TTL cable (e.g. /dev/ttyUSB1, COM4)")
    # NOTE: --simulate was removed 2026-07-12 per user command.  Real Arduino only.
    ap.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR),
                     help="folder for /data /raw /calibration "
                          "(default: ~/Desktop/TPQI_Data)")
    ns = ap.parse_args(argv)

    base = Path(ns.data_dir).expanduser().resolve()
    base.mkdir(parents=True, exist_ok=True)

    # Install crash + app logging BEFORE any Qt call. If the app dies from here on,
    # the traceback lands in <base>/logs/crash.log.
    logging_setup.install(base)
    import logging
    logging.getLogger("tpqi").info(
        f"Starting TPQI Diagnostic Station v{__version__}  "
        f"·  data_dir={base}  ·  port={ns.port}")

    if ns.port is None:
        print("\nERROR: --port is required.  Simulator mode was removed 2026-07-12.\n"
              "  Usage:  python -m app.main --port /dev/ttyACM0\n")
        return 2

    try:
        cal_store = CalibrationStore(base)
        calibration = cal_store.latest_ct() or CtCalibration()

        # D-193: an unplugged Mega / PZEM cable is an operator fix, not a crash.
        try:
            backend = make_backend(ns.port)
            pzem = None
            if ns.pzem_port:
                from .pzem_usb import PzemUsbReader
                pzem = PzemUsbReader(ns.pzem_port); pzem.start()
        except SerialException as e:
            logging.getLogger("tpqi").error(f"Serial port unavailable: {e}")
            print(f"\nERROR: {e}\n  Check the USB cable, then run `ls /dev/ttyUSB*` "
                  "and pass the right --port / --pzem-port.\n", file=sys.stderr)
            return 3

        app = QApplication(sys.argv)
        # D-113 Block 2: qt-material dark theme with a workshop-appropriate
        # accent. Falls back to the legacy dark palette if qt_material is
        # unavailable (unlikely, but the app must never fail to start over
        # a stylesheet).
        try:
            from qt_material import apply_stylesheet
            apply_stylesheet(app, theme="dark_teal.xml")
        except Exception:
            apply_dark_palette(app)
        win = MainWindow(base, backend, calibration, pzem=pzem)
        win.show()
        return app.exec()
    except Exception:
        logging.getLogger("tpqi").exception("Fatal error during startup")
        raise


if __name__ == "__main__":
    raise SystemExit(main())
