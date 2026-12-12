"""3-panel core test screen (COWORK §7).

LEFT   — dependency-grouped checklist (COLD/HOT) + live TPQI
MIDDLE — active step + orders + stopwatch + PAUSE / E-STOP
RIGHT  — every sensor live with a plain-language note + KKTC clock
"""

from __future__ import annotations

import json
import math
from datetime import datetime

from PyQt6.QtCore import QEventLoop, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..config import (
    CYCLING_INRUSH_MS,
    CYCLING_N_CYCLES,
    CYCLING_OFF_S,
    CYCLING_ON_S,
    CYCLING_START_PF_S,
    CYCLING_STEADY_TAIL_S,
    IR_SECOND_READING_S,
    KKTC_TZ,
    OPERATIONAL_RUN_DEFAULT_S,
    PI_ABSORPTION_S,
    PI_TEST_VOLTAGE_V,
    PUMP_DEADHEAD_CAP_S,
    SUB_B_CLOSED_WINDOW_S,
    SUB_B_OPEN_WINDOW_S,
)
from ..corrections import CtCalibration, correct_current, correct_power
from ..cycling_test import (
    CyclingRunState,
    compute_cycling,
    summarise_cycle,
)
from ..installation_test import (
    InstallationRun,
    compute_installation,
    db_spl_to_pressure,
)
from ..pi_test import compute_ir_check, recommend_pi
from ..protocol import band_status, record_skip, step_report
from ..safety_trip import SafetyTrip, sweep_check
from ..state_machine import Step, TestEngine
from ..storage import MotorFolder, Nameplate
from ..sub_b_efficiency import compute_sub_b, recommend_sub_b
from ..thermal_gate import ThermalGate
from ..validator import AgeSample, SlowSample
from .widgets import (
    ChecklistRow,
    OrderLabel,
    SensorTile,
    Stopwatch,
    TpqiGauge,
)


def _pi_txt(x) -> str:
    """D-144: an unmeasurable PI (over-range / grounded) is shown as n/a."""
    return "n/a" if x is None else f"{x:.2f}"


def _megger_row(d: dict) -> str:
    """D-177: checklist text for pi_test.json — the 1/3-min intact check, or
    an archived motor's PI result."""
    if d.get("method") != "ir_1min_3min":
        return f"PI = {_pi_txt(d.get('pi'))} ({d.get('band', '?')})"

    def r(k: str) -> str:
        return f"≥{d.get(k):g}" if d.get(k + "_over_range") else f"{d.get(k):g}"
    return f"{d.get('band')} — {r('r_1min_mohm')} / {r('r_3min_mohm')} MΩ (1 / 3 min)"


def _pct(x) -> str:
    """D-143: a drift that could not be computed is shown as n/a, never 0 %."""
    return "n/a" if x is None else f"{x:.1f} %"


# Per-motor capture CSVs (post-D-78 layout). One table so every flush —
# step end and E-stop alike — writes the same header.
_CSV_HEADERS = {
    "raw_coldstart.csv": ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable"],
    "raw_noload.csv": ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable", "state"],
    "raw_operational.csv": ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable"],
    "raw_pump.csv": ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable", "phase"],
    "raw_cycling.csv": ["cycle", "t_on_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable"],
}


def _opt_float(x) -> float | None:
    """D-176: stored null stays None (not measured), never 0.0."""
    return None if x is None else float(x)


def _vib_txt(v: float | None) -> str:
    return "NOT MEASURED (MPU failed/frozen)" if v is None else f"{v:.2f} mm/s"


class TestScreen(QWidget):
    """The core screen. Runs the whole COLD→HOT→DONE chain."""
    finished = pyqtSignal()

    def __init__(self, motor_folder: MotorFolder, nameplate: Nameplate,
                 ct_calibration: CtCalibration, resuming: bool = False,
                 relays=None, parent=None, day_ambient=None):
        super().__init__(parent)
        import logging
        self._log = logging.getLogger("tpqi.test_screen")

        self.mf = motor_folder
        self._day_ambient = day_ambient     # D-155: callable → today's MAX6675 ambient or None
        self.pzem_source = "mega"           # D-160: MainWindow sets "usb" with --pzem-port
        self.nameplate = nameplate
        self.cal = ct_calibration
        self._cal_refusal = ct_calibration.refusal_reason()   # D-116
        self.thermal = ThermalGate()
        self._paused = False
        self.safety = SafetyTrip()            # D-209: one owner, latching
        # D-208 (R12): every test runs UNCOUPLED — the pump-coupled run and the
        # Sub-B pump-as-dynamometer efficiency are RETIRED. The nameplate's
        # "pump fitted" fact is kept as recorded; it no longer selects any step.
        self._coupled = False
        self.sweep_v_ceiling: float | None = None   # D-210: set while the sweep wizard is open
        self._resuming = resuming
        self.relays = relays          # RelayBus (may be None in some tests)

        # buffers for CSV captures during hot steps
        self._noload_rows: list[list] = []
        self._op_rows: list[list] = []
        self._pump_rows: list[list] = []
        self._coldstart_rows: list[list] = []
        # D-118: per CSV, (rows already on disk, last such row object).
        self._flushed: dict[str, tuple[int, object]] = {}
        # pump 2-state protocol (D-11/D-12)
        self._pump_phase: str | None = None      # 'closed' or 'open' or None
        self._pump_phase_started: float = 0.0
        self._pump_closed_samples: list[dict] = []
        self._pump_open_samples: list[dict] = []
        # PI test countdown state
        self._pi_started_at: float | None = None
        self._pi_r1: tuple[float, bool] | None = None    # D-177: (MΩ, over_range)
        self._pi_r3: tuple[float, bool] | None = None
        # Cycling test state (D-14)
        self._cyc_state: CyclingRunState | None = None
        self._cyc_rows: list[list] = []                  # raw CSV of the whole cycling test
        # D-155: ambient = firmware TAMB when present, else the operator's
        # room-thermometer entry (ambient.json); never a 25 °C stand-in.
        self._last_tamb: float = float("nan")
        self._ambient_c: float | None = self._load_ambient()
        # Installation test (Sub-D) state — D-78: mic buffer + mic samples removed
        self._inst_phase: str | None = None    # "anchored" | "unanchored" | None
        self._inst_phase_started: float = 0.0
        self._inst_anchored: InstallationRun | None = None
        self._inst_unanchored: InstallationRun | None = None
        self._inst_vib_samples: list[float] = []
        self._last_vib_rms: float | None = None
        self._inst_vib_failed = 0           # D-176: MPU-failed windows in the current Sub-D phase

        # ---- engine (state machine).  Passing a NO-OP on_state_change here;
        # we wire the real callback AFTER the UI is built (below) so nameplate_complete
        # doesn't try to touch widgets that don't exist yet.  Energise/de-energise
        # hooks flip the SSR as a safety default (INA226 removed per D-78).
        def _on_energise():
            if self.relays and not self.relays.motor_energise() and getattr(self.relays, "refused_reason", None):
                why = self.relays.refused_reason         # D-209 interlock refused M1
                self._defer(lambda: (self.engine.abort_energise(), self.stopwatch.stop(),
                                     self.order.warn(f"MOTOR NOT STARTED — {why}")))
        def _on_de_energise():
            if self.relays:
                self.relays.motor_deenergise()
        self.engine = TestEngine(self.thermal,
                                  on_state_change=lambda s: None,
                                  on_alert=lambda m: None,
                                  on_energise=_on_energise,
                                  on_de_energise=_on_de_energise)

        # ---- Build UI FIRST so self.order / self.row_R / etc exist ----
        root = QHBoxLayout(self); root.setContentsMargins(8, 8, 8, 8); root.setSpacing(8)
        root.addWidget(self._build_left(),   3)
        root.addWidget(self._build_middle(), 5)
        root.addWidget(self._build_right(),  4)

        # ---- Now that the widgets exist, hook the engine callbacks
        # and commit the nameplate.  This is the correct order —
        # nameplate_complete() emits a state-change → _render_step() → uses self.order.
        self.engine.on_state_change = self._on_state_change
        self.engine.on_alert = self._on_alert

        self.engine.nameplate_complete(
            i_fl_a=nameplate.i_rated_a,
            r_nominal_ohm=nameplate.r_nominal_ohm,
            has_pump=False,                      # D-208 / R12: every test runs uncoupled
            p_rated_kw=nameplate.p_rated_kw)          # D-203
        # D-08 amendment: honour the "arrived cold from shelf" fast path.
        if getattr(nameplate, "arrived_cold", False):
            self.thermal.mark_arrived_cold()
            self.engine.ctx.arrived_cold = True

        # Resume: replay everything that's already on disk so the operator
        # picks up where they left off instead of redoing done work.
        if resuming:
            self._replay_from_folder()

        # 1 Hz UI tick
        self._ui_timer = QTimer(self); self._ui_timer.setInterval(500)
        self._ui_timer.timeout.connect(self._tick)
        self._ui_timer.start()

        self._log.info(
            f"TestScreen ready for motor {motor_folder.mid.raw} "
            f"(has_pump={nameplate.has_pump}, arrived_cold="
            f"{getattr(nameplate, 'arrived_cold', False)}, "
            f"resuming={resuming})")

    # ─────────────────────── Resume replay ───────────────────────
    def _replay_from_folder(self) -> None:
        """Walk what's on disk and advance state + checklist accordingly.

        Order: resistance → cold-PF → PI → no-load → operational → cycling → pump.
        We stop advancing at the first missing step so the operator restarts
        there.
        """
        import json
        base = self.mf.base
        log = self._log

        # D-38 / D-39: restore mechanical_observations from summary.json so
        # every operator-input veto/downweight in the diagnostic engine is
        # available on resume without asking the operator again.
        summary_path = base / "summary.json"
        if summary_path.exists():
            try:
                sd = json.loads(summary_path.read_text(encoding="utf-8"))
                mo = sd.get("mechanical_observations") or {}
                for field_name in ("hand_spin", "bearing_sound",
                                     "switch_caps_freshly_serviced",
                                     "radial_play", "axial_play"):
                    v = mo.get(field_name)
                    if v and v != "not_checked":
                        setattr(self.engine.ctx, field_name, v)
                if mo:
                    log.info(f"Resume: restored mechanical_observations {mo}")
            except Exception as e:
                log.warning(f"Resume: mechanical_observations restore failed — {e}")

        # ---- Resistance
        p = base / "raw_resistance.json"
        if p.exists():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                r = float(d.get("R_meas_ohm") or 0.0)
                if r > 0:
                    self.engine.resistance_captured(r)
                    self.row_R.set_state("done", f"R = {r:.2f} Ω  (resumed)")
                    log.info(f"Resume: resistance = {r:.3f} Ω replayed")
                else:
                    return
            except Exception as e:
                log.warning(f"Resume: raw_resistance.json unreadable — {e}")
                return
        else:
            self.order.info("COLD BLOCK — resuming.  Continue with winding resistance.")
            return

        # ---- Cold-PF (we don't have a JSON, only the CSV; if it's there,
        # trust that cold-PF was captured and advance past it).
        if (base / "raw_coldstart.csv").exists():
            # Prefer tpqi.json (has explicit captured PF); fall back to
            # replaying the raw CSV — find the sample closest to t = 5 s.
            pf_val = None
            tp = base / "tpqi.json"
            if tp.exists():
                try:
                    d = json.loads(tp.read_text(encoding="utf-8"))
                    pf_val = d.get("inputs", {}).get("PF_steady_state",
                              d.get("inputs", {}).get("PF_coldstart"))
                except Exception:
                    pass
            if pf_val is None:
                try:
                    from ..config import COLDSTART_PF_TARGET_S
                    from ..state_machine import TestEngine
                    thresh = TestEngine._COLDSTART_ONSET_THRESHOLD_A
                    with (base / "raw_coldstart.csv").open() as f:
                        lines = f.readlines()
                    # Header (new, D-78): t_s, V, I, P, PF, T_fan, T_shaft, T_cable
                    # Header (legacy):    t_s, V, I, P, PF, RPM, T_fan, T_shaft, T_cable
                    # We index only t=0, I=2, PF=4 — stable across both layouts.
                    # ANCHOR TO CURRENT ONSET (D-31): stopwatch t=0 is when
                    # the SSR command was sent, but real current appears
                    # some seconds later (SSR + contactor + magnetising delay).
                    # Report §5.4 says "capture at t≈5s post-energise" — that
                    # means 5 s after CURRENT actually flows, not 5 s after
                    # the button. Find the first row where I > onset threshold,
                    # then locate the sample closest to that time + TARGET.
                    onset_t = None
                    best_row, best_dt, capture_t = None, 1e9, None
                    for ln in lines[1:]:
                        parts = ln.strip().split(",")
                        if len(parts) < 5:
                            continue
                        try:
                            t = float(parts[0])
                            i = float(parts[2])
                            pf = float(parts[4])
                        except ValueError:
                            continue
                        if onset_t is None:
                            if i >= thresh:
                                onset_t = t
                            continue
                        # Anchored to onset now
                        dt = abs((t - onset_t) - COLDSTART_PF_TARGET_S)
                        if dt < best_dt:
                            best_dt = dt
                            best_row = pf
                            capture_t = t - onset_t
                    if best_row is not None:
                        pf_val = best_row
                        self.engine.ctx.pf_onset_delay_s = round(onset_t, 3)
                        self.engine.ctx.pf_capture_time_s = round(capture_t, 2)
                        log.info(f"Resume: replayed PF_steady_state={pf_val:.3f} "
                                 f"@ Δ={capture_t:.2f}s post-onset "
                                 f"(onset delay from SSR={onset_t:.2f}s)")
                    elif onset_t is None:
                        log.warning("Resume: no current onset found in "
                                     "raw_coldstart.csv — motor may not have "
                                     "run during cold-PF test.")
                except Exception as e:
                    log.warning(f"Resume: could not replay coldstart PF — {e}")
            if pf_val is not None:
                self.engine.ctx.pf_steady_state = float(pf_val)
                self.engine.ctx.pf_capture_time_s = 5.0
            self.engine._recompute_tpqi()
            self.engine._goto(Step.COLD_PI)
            self.row_PF.set_state("done", "cold-PF captured (resumed)")
            log.info("Resume: cold-PF advanced")
        else:
            self.order.info("COLD BLOCK — resuming.  Continue with cold-start PF.")
            return

        # ---- PI
        pi_file = base / "pi_test.json"
        if pi_file.exists():
            try:
                d = json.loads(pi_file.read_text(encoding="utf-8"))
                self.row_PI.set_state("done", f"{_megger_row(d)}  (resumed)")
                # Advance past PI in the state machine
                from ..pi_test import PiResult
                self.engine.ctx.pi_result = PiResult(**{
                    k: d.get(k) for k in
                    ("r_1min_mohm","r_10min_mohm","pi","band",
                     "test_voltage_v","verdict","dated",
                     "r_3min_mohm","r_1min_over_range","r_3min_over_range","method")
                    if k in d
                })
                self.engine._goto(Step.HOT_NOLOAD)
                log.info("Resume: PI advanced")
            except Exception as e:
                log.warning(f"Resume: pi_test.json unreadable — {e}")
        else:
            # PI is optional — if it wasn't done, the current step is COLD_PI
            # and the operator can choose to run or skip.
            self.order.info("COLD BLOCK — resuming at PI step (optional).")
            return

        # ---- No-load — replay median I from the "steady" rows so I_NL is
        # restored into ctx (without it, TPQI can't compute after a resume).
        if (base / "raw_noload.csv").exists():
            try:
                with (base / "raw_noload.csv").open() as f:
                    lines = f.readlines()
                # Header (new, D-78): t_s, V, I, P, PF, T_fan, T_shaft, T_cable, state
                # Header (legacy):    t_s, V, I, P, PF, RPM, T_fan, T_shaft, T_cable, state
                # I is stable at parts[2]; "state" is always the last column.
                # D-138: the captured I_NL is in tpqi.json (as PF is, above).
                # The CSV fallback uses I AS CAPTURED — it is already
                # calibrated; the old "× current a" applied the calibration
                # twice (or another PZEM unit's slope to old data). Rows below
                # the current-onset threshold are not steady no-load (D-136).
                from ..state_machine import TestEngine
                i_nl = None
                tp = base / "tpqi.json"
                if tp.exists():
                    try:
                        v = json.loads(tp.read_text(encoding="utf-8")).get("inputs", {}).get("I_NL_A")
                        i_nl = float(v) if v is not None else None
                    except (ValueError, TypeError):
                        i_nl = None
                steady_is: list[float] = []
                for ln in lines[1:]:
                    parts = ln.strip().split(",")
                    if len(parts) < 9: continue
                    if parts[-1].strip() != "steady": continue
                    try:
                        v_i = float(parts[2])
                    except ValueError:
                        continue
                    if v_i >= TestEngine._COLDSTART_ONSET_THRESHOLD_A:
                        steady_is.append(v_i)
                if i_nl is None and steady_is:
                    steady_is.sort()
                    i_nl = steady_is[len(steady_is) // 2]
                if i_nl is not None:
                    self.engine.ctx.i_nl_a = i_nl
                    self.engine._recompute_tpqi()
                    log.info(f"Resume: restored I_NL = {i_nl:.3f} A "
                             f"({'tpqi.json' if tp.exists() else f'median of {len(steady_is)} steady rows'})")
                    self.row_NL.set_state("done", f"I_NL = {i_nl:.2f} A (resumed)")
                else:
                    self.row_NL.set_state("done", "no-load captured (resumed)")
            except Exception as e:
                log.warning(f"Resume: could not replay no-load I — {e}")
                self.row_NL.set_state("done", "no-load captured (resumed)")
            self.engine._goto(Step.HOT_OPERATIONAL)
            log.info("Resume: no-load advanced")
        else:
            self.order.info("HOT BLOCK — resuming.  Continue with no-load run.")
            return

        # ---- Operational
        if (base / "raw_operational.csv").exists():
            self.row_OP.set_state("done", "operational captured (resumed)")
            self.engine._goto(Step.HOT_CYCLING)
            log.info("Resume: operational advanced")
        else:
            self.order.info("HOT BLOCK — resuming.  Continue with operational run.")
            return

        # ---- Cycling  (both "done" and "explicitly skipped" advance past it)
        if (base / "cycling_test.json").exists():
            try:
                d = json.loads((base / "cycling_test.json").read_text())
                self.row_CY.set_state("done",
                    f"{d.get('verdict', '?')} (drift {_pct(d.get('max_drift_pct'))})")
                # D-41 #5: the real constructor (a renamed field fails loudly);
                # D-197: per-cycle samples kept.
                from ..cycling_test import cycling_result_from_dict
                self.engine.ctx.cycling_result = cycling_result_from_dict(d)
            except Exception as e:
                log.warning(f"Resume: cycling_test.json restore failed — {e}")
                self.row_CY.set_state("done", "captured (resumed)")
            self.engine._goto(Step.HOT_INSTALLATION)
            log.info("Resume: cycling advanced")

        # ---- Installation (Sub-D)
        if (base / "installation_test.json").exists():
            try:
                d = json.loads((base / "installation_test.json").read_text())
                self.row_IN.set_state("done",
                    f"{d.get('verdict', '?')} (max ratio {d.get('max_ratio', 0):.2f}×)")
                # D-41 audit-fix #5: use the REAL InstallationResult constructor.
                # Same reasoning as cycling: catches field-renames at load time.
                from ..installation_test import InstallationResult, InstallationRun
                def _mk_run(k):
                    return InstallationRun(
                        condition=(d.get(k) or {}).get("condition", k),
                        vib_rms_mm_s=_opt_float((d.get(k) or {}).get("vib_rms_mm_s")),   # D-176
                        mic_level_adc=float((d.get(k) or {}).get("mic_level_adc", 0.0)),
                        duration_s=float((d.get(k) or {}).get("duration_s", 0.0)),
                        n_samples=int((d.get(k) or {}).get("n_samples", 0)),
                        housing_c_end=float((d.get(k) or {}).get("housing_c_end", 0.0)),
                    )
                self.engine.ctx.installation_result = InstallationResult(
                    anchored=_mk_run("anchored"),
                    unanchored=_mk_run("unanchored"),
                    vib_ratio=_opt_float(d.get("vib_ratio")),   # D-176: None = not measured
                    sound_ratio=float(d.get("sound_ratio", 0.0)),
                    max_ratio=float(d.get("max_ratio", 0.0)),
                    verdict=d.get("verdict", ""),
                    plain_note=d.get("plain_note", ""),
                    dated=d.get("dated", ""),
                )
            except Exception as e:
                log.warning(f"Resume: installation_test.json restore failed — {e}")
                self.row_IN.set_state("done", "captured (resumed)")
            self.engine._goto(Step.DONE)   # D-178: pump is off-rig (Pump Test dialog)
            log.info("Resume: installation advanced")

        # Pump / Sub-B: operator decides from here.

        # ──────────────────────────────────────────────────────────────────
        # AUTO-REFRESH derived files at the end of every resume so stale
        # pre-calibration or pre-D-3x values in tpqi.json / summary.json get
        # replaced with the values just recomputed from raw. The operator
        # never has to manually click "Recompute from raw" after a resume.
        # ──────────────────────────────────────────────────────────────────
        self._auto_refresh_derived_files(reason="resume")

    def _auto_refresh_derived_files(self, reason: str = "manual edit",
                                      alert_on_new_finding: bool = False) -> None:
        """Write tpqi.json + summary.json from the CURRENT ctx (already
        loaded from raw + retroactive calibration + onset anchoring). Called
        automatically at the end of resume replay and after any manual
        checklist edit so the JSON files always reflect the ctx.

        Also appends a `manual_corrections.md` entry when reason != 'resume',
        so every operator override is separately auditable.

        D-37: also runs the rule-based diagnostic engine and writes
        `diagnostics.json`. If `alert_on_new_finding=True` and any hypothesis
        crosses `DIAGNOSTICS_ALERT_THRESHOLD_PCT`, pops a live warning."""
        ctx = self.engine.ctx
        try:
            if ctx.tpqi is not None:
                payload = {
                    **self._tpqi_payload(),
                    "calibration_at_compute": {
                        "a": self.cal.a, "b": self.cal.b,
                        "n_loops": self.cal.n_loops, "dated": self.cal.dated,
                    },
                    "auto_refresh_reason": reason,
                    "auto_refresh_at": datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
                }
                self.mf.write_json("tpqi.json", payload, allow_overwrite=True)
            # D-199: TPQI v2 (rewind equivalence) — the validated-path verdict.
            from ..tpqi_v2 import tpqi_v2_for_folder
            self.mf.write_json("tpqi_v2.json", tpqi_v2_for_folder(self.mf.base).as_dict(),
                               allow_overwrite=True)

            # D-37: run diagnostic engine and persist
            try:
                from ..diagnostics import compute_diagnostics
                dr = compute_diagnostics(ctx, self.mf, self.nameplate)
                ctx.diagnostics_result = dr
                self.mf.write_json("diagnostics.json", dr.as_dict(),
                                     allow_overwrite=True)
                # Live popup for high-confidence findings (D-37 UX choice)
                if alert_on_new_finding and dr.ranked:
                    from ..config import DIAGNOSTICS_ALERT_THRESHOLD_PCT
                    top = dr.ranked[0]
                    if top.confidence >= DIAGNOSTICS_ALERT_THRESHOLD_PCT:
                        try:
                            from PyQt6.QtWidgets import QMessageBox
                            msg = (f"<b>{top.display_name}</b>  "
                                    f"— confidence {top.confidence:.0f}%<br><br>"
                                    f"{top.plain_reasoning}<br><br>"
                                    "See Data Review → Diagnostic Findings for "
                                    "the full ranked list.")
                            QMessageBox.warning(self, "Diagnostic finding", msg)
                        except Exception:
                            pass
            except Exception as e:
                self._log.warning(f"Diagnostics compute failed: {e}")

            # Re-write summary so it picks up ctx.diagnostics_result
            self._write_summary_only()
            self.mf.log(f"Auto-refreshed tpqi.json + summary.json + "
                        f"diagnostics.json ({reason})")
        except Exception as e:
            self._log.warning(f"Auto-refresh failed: {e}")

        if reason != "resume":
            # Append a manual-corrections audit line so the operator sees
            # exactly what changed and when.
            try:
                path = self.mf.base / "manual_corrections.md"
                with path.open("a") as f:
                    f.write(f"\n- {datetime.now(KKTC_TZ).isoformat(timespec='seconds')} — "
                            f"operator edit via UI: {reason}. TPQI now = "
                            f"{ctx.tpqi.tpqi if ctx.tpqi else 'null'} "
                            f"({ctx.tpqi.band if ctx.tpqi else '—'}). "
                            f"Sub-scores S_Ra={ctx.tpqi.s_ra if ctx.tpqi else '—'} "
                            f"S_Ic={ctx.tpqi.s_ic if ctx.tpqi else '—'} "
                            f"S_PF={ctx.tpqi.s_pf if ctx.tpqi else '—'}.\n")
            except Exception:
                pass

    # ─────────── panels ───────────
    def _build_left(self) -> QWidget:
        f = QFrame(); f.setStyleSheet("QFrame { background:#141414; border:1px solid #2a2a2a;"
                                       " border-radius:6px; }")
        v = QVBoxLayout(f); v.setContentsMargins(10, 10, 10, 10); v.setSpacing(4)

        v.addWidget(_section_header("MOTOR"))
        v.addWidget(QLabel(f"<span style='color:#eee'>{self.mf.mid.raw}</span><br>"
                           f"<span style='color:#8fbcff'>{self.nameplate.manufacturer} · "
                           f"{_kw(self.nameplate.p_rated_kw)}</span>"))

        v.addWidget(_section_header("COLD BLOCK"))
        self.row_R  = ChecklistRow("Winding resistance")
        self.row_PF = ChecklistRow("Cold-start power factor")
        self.row_PI = ChecklistRow("Polarisation Index (optional)")
        v.addWidget(self.row_R); v.addWidget(self.row_PF); v.addWidget(self.row_PI)

        v.addWidget(_section_header("HOT BLOCK"))
        self.row_NL = ChecklistRow("No-load run")
        self.row_OP = ChecklistRow("Operational run")
        self.row_CY = ChecklistRow("Cycling test (optional)")
        self.row_IN = ChecklistRow("Installation test — Sub-D")
        self.row_PU = ChecklistRow("Pump run (2-state)")
        self.row_SB = ChecklistRow("Sub-B efficiency")

        # ── click-to-edit wiring for the left-panel checklist ──
        # Operator can click any row to modify a prior entry / re-run a test.
        self.row_R.clicked.connect(self._redo_resistance)
        self.row_PF.clicked.connect(lambda: self._redo_step(Step.COLD_PF, needs_energise=True))
        self.row_PI.clicked.connect(self._redo_pi)
        self.row_NL.clicked.connect(lambda: self._redo_step(Step.HOT_NOLOAD, needs_energise=True))
        self.row_OP.clicked.connect(lambda: self._redo_step(Step.HOT_OPERATIONAL, needs_energise=True))
        self.row_CY.clicked.connect(lambda: self._redo_step(Step.HOT_CYCLING, needs_energise=True))
        self.row_IN.clicked.connect(lambda: self._redo_step(Step.HOT_INSTALLATION, needs_energise=True))
        self.row_PU.clicked.connect(lambda: self._redo_step(Step.HOT_PUMP, needs_energise=True))
        self.row_SB.clicked.connect(self._redo_sub_b_info)
        v.addWidget(self.row_NL); v.addWidget(self.row_OP); v.addWidget(self.row_CY)
        v.addWidget(self.row_IN); v.addWidget(self.row_PU); v.addWidget(self.row_SB)
        # D-178: pump pressure is tested off the rig (toolbar → Pump Test: bar + A);
        # the live pump run and Sub-B rows are no longer steps.
        self.row_PU.set_state("na", "off-rig — toolbar → Pump Test")
        self.row_SB.set_state("na", "needs flow — not measured")
        self.row_PU.hide(); self.row_SB.hide()

        v.addWidget(_section_header("EXPERT"))
        self.row_EX = ChecklistRow("Mehmet's grade")
        v.addWidget(self.row_EX)
        expert_btn = QPushButton("Add expert grade")
        expert_btn.setStyleSheet(_BTN_MUTED); expert_btn.clicked.connect(self._add_expert_grade)
        v.addWidget(expert_btn)

        v.addStretch(1)
        v.addWidget(_section_header("TPQI"))
        self.gauge = TpqiGauge(); v.addWidget(self.gauge)
        self.tpqi_note = QLabel("waiting for R, I_NL, and cold-PF")
        self.tpqi_note.setStyleSheet("color:#8fbcff; font-style:italic; font-size:11px;")
        self.tpqi_note.setWordWrap(True); v.addWidget(self.tpqi_note)
        self.row_R.set_state("active")
        return f

    def _build_middle(self) -> QWidget:
        f = QFrame(); f.setStyleSheet("QFrame { background:#181818; border:1px solid #2a2a2a;"
                                       " border-radius:6px; }")
        v = QVBoxLayout(f); v.setContentsMargins(16, 16, 16, 16); v.setSpacing(12)

        self.order = OrderLabel(); self.order.info("Ready — begin with the COLD BLOCK.")
        v.addWidget(self.order)

        # D-209: latched safety-trip banner — only the operator clears it
        self.trip_banner = QLabel(); self.trip_banner.setWordWrap(True)
        self.trip_banner.setStyleSheet("background:#b00020; color:white; font-weight:bold; padding:8px;")
        self.btn_trip_reset = QPushButton("Reset trip (I have checked the motor)")
        self.btn_trip_reset.clicked.connect(self.reset_trip)
        self.trip_banner.hide(); self.btn_trip_reset.hide()
        v.addWidget(self.trip_banner); v.addWidget(self.btn_trip_reset)

        # stopwatch
        self.stopwatch = Stopwatch(); v.addWidget(self.stopwatch)

        # per-step action row
        self.action_row = QHBoxLayout()
        self.btn_primary = QPushButton("Start"); self.btn_primary.setStyleSheet(_BTN_PRIMARY)
        self.btn_secondary = QPushButton("Skip"); self.btn_secondary.setStyleSheet(_BTN_MUTED)
        self.btn_primary.clicked.connect(self._primary_action)
        self.btn_secondary.clicked.connect(self._secondary_action)
        self.action_row.addStretch(1); self.action_row.addWidget(self.btn_secondary)
        self.action_row.addWidget(self.btn_primary); self.action_row.addStretch(1)
        v.addLayout(self.action_row)

        v.addStretch(1)

        # pause / e-stop
        row = QHBoxLayout()
        self.btn_pause = QPushButton("PAUSE"); self.btn_pause.setStyleSheet(_BTN_WARN)
        self.btn_pause.clicked.connect(self._toggle_pause)
        self.btn_estop = QPushButton("⚠  EMERGENCY STOP"); self.btn_estop.setStyleSheet(_BTN_DANGER)
        self.btn_estop.clicked.connect(self._e_stop)
        row.addWidget(self.btn_pause, 1); row.addWidget(self.btn_estop, 2); v.addLayout(row)

        # D-89 (PART C5) — 250 Hz burst FFT trigger
        row_burst = QHBoxLayout()
        self.btn_burst = QPushButton("250 Hz Burst FFT (2 s)")
        self.btn_burst.setStyleSheet(_BTN_MUTED)
        self.btn_burst.setToolTip(
            "Fires T1 to the Arduino → 2 s of 250 Hz vibration is streamed and "
            "analysed for 1×/2× shaft harmonics per PART C6. Requires the motor "
            "to be energised for meaningful spin frequency."
        )
        self.btn_burst.clicked.connect(self._trigger_burst_fft)
        row_burst.addWidget(self.btn_burst)
        v.addLayout(row_burst)

        self._render_step()
        return f

    def _build_right(self) -> QWidget:
        f = QFrame(); f.setStyleSheet("QFrame { background:#141414; border:1px solid #2a2a2a;"
                                       " border-radius:6px; }")
        v = QVBoxLayout(f); v.setContentsMargins(10, 10, 10, 10); v.setSpacing(6)

        self._clock = QLabel(""); self._clock.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._clock.setStyleSheet("color:#f0ad4e; font-family: Consolas,Menlo,monospace;"
                                    "font-size:16px; padding:6px; border:1px solid #333;")
        v.addWidget(self._clock)

        self.t_V   = SensorTile("Voltage",  "V")
        self.t_I   = SensorTile("Current",  "A")
        self.t_P   = SensorTile("Power",    "W")
        self.t_PF  = SensorTile("Power factor")
        self.t_HZ  = SensorTile("Frequency","Hz")
        self.t_T1  = SensorTile("Housing 1","°C")
        self.t_T2  = SensorTile("Housing 2","°C")
        self.t_T3  = SensorTile("Housing 3","°C")
        self.t_TA  = SensorTile("Ambient",  "°C")
        self.t_VIB  = SensorTile("Vib index",   "≈mm/s@50Hz")   # D-189: EQ-36 approximation
        self.t_FL   = SensorTile("Flow",        "L/min")
        self.t_FP   = SensorTile("Flow pulses", "")

        grid = QGridLayout(); grid.setSpacing(4)
        tiles = [self.t_V, self.t_I, self.t_P, self.t_PF, self.t_HZ,
                 self.t_T1, self.t_T2, self.t_T3, self.t_TA, self.t_VIB,
                 self.t_FL, self.t_FP]
        for i, t in enumerate(tiles):
            grid.addWidget(t, i // 2, i % 2)
        v.addLayout(grid)

        v.addStretch(1)
        self._calib_label = QLabel(""); self._calib_label.setStyleSheet(
            "color:#666; font-size:11px; padding-top:4px;")
        v.addWidget(self._calib_label)
        self._update_calib_label()
        self._record_calibration_used()
        return f

    def _update_calib_label(self) -> None:
        if self._cal_refusal:
            self._calib_label.setText(f"ELECTRICAL OUTPUTS DISABLED — {self._cal_refusal}")
            self._calib_label.setStyleSheet("color:#b00020; font-weight:bold; padding-top:4px;")
            return
        self._calib_label.setText(
            f"CT calibration · {self.cal.unit_label} · N_loops={self.cal.n_loops} · "
            f"a={self.cal.a:.3f} b={self.cal.b:+.2f}\ndated {self.cal.dated}")

    def set_calibration(self, cal: CtCalibration) -> None:
        """D-116: swap the live calibration (from the Calibration dialog)."""
        self.cal = cal
        self._cal_refusal = cal.refusal_reason()
        self._update_calib_label()
        self._record_calibration_used()

    def _record_calibration_used(self) -> None:
        """D-116: append-only history of every calibration this motor folder's
        I/P were corrected with. A folder that already holds raw CSVs when the
        first record is made gets a 'not recorded' sentinel first, so its
        earlier rows can never be claimed for the current calibration."""
        import json
        from dataclasses import asdict
        p = self.mf.path("calibration_used.json")
        if p.exists():
            hist = json.loads(p.read_text(encoding="utf-8"))["history"]
        elif any(self.mf.base.glob("raw_*.csv")):
            hist = [{"calibration": None, "applied_from": None,
                     "refused": "pre-D-116 capture — calibration not recorded"}]
        else:
            hist = []
        entry = {"calibration": asdict(self.cal), "refused": self._cal_refusal}
        if hist and all(hist[-1].get(k) == v for k, v in entry.items()):
            return
        entry["applied_from"] = datetime.now(KKTC_TZ).isoformat(timespec="seconds")
        hist.append(entry)
        self.mf.write_json("calibration_used.json", {"history": hist}, allow_overwrite=True)
        self.mf.log(f"Calibration in use: {self.cal.unit_label or '(none)'} "
                    f"a={self.cal.a} b={self.cal.b} N={self.cal.n_loops}"
                    + (f" — REFUSED: {self._cal_refusal}" if self._cal_refusal else ""))

    def _refuse_if_uncalibrated(self) -> bool:
        """D-116: electrical steps do not start on a refused calibration."""
        if not self._cal_refusal:
            return False
        QMessageBox.warning(self, "PZEM not calibrated",
            f"Electrical outputs are refused: {self._cal_refusal}.\n\n"
            "Toolbar → Calibration: record ≥3 clamp readings at different loads "
            "for the installed PZEM, then start this step.")
        return True

    # ─────────── serial feed (called by app.main) ───────────
    @staticmethod
    def _defer(fn) -> None:
        """D-175: anything that may open a dialog runs AFTER the serial pump
        returns. A modal dialog opened inside feed_slow stopped the pump (Qt
        never re-enters a running timer slot): motor #1's tripwire warning
        froze data handling 37.8 s, the heartbeat stopped and the firmware
        watchdog cut the motor mid no-load."""
        QTimer.singleShot(0, fn)

    def on_firmware_motor_cut(self) -> None:
        """D-175: the firmware opened the SSR on its own (host-silence
        watchdog). The step's capture stops here — rows recorded after this
        would be motor-OFF rows presented as test data."""
        if self.engine.energised:
            self.engine.abort_energise()
            self.stopwatch.stop()
            self.mf.log("FIRMWARE WATCHDOG cut the motor — step capture stopped; re-run this step")
            self.order.warn("MOTOR CUT BY FIRMWARE WATCHDOG — this step's capture stopped. Re-run the step.")

    # ─────────── D-209 automatic SSR cut-off ───────────
    def interlock_reason(self) -> str | None:
        """Asked by RelayBus before every M1 (R12)."""
        if self.safety.latched:
            return f"SAFETY TRIP latched — {self.safety.reason}. Press 'Reset trip' first."
        if not SafetyTrip.armed_for(self.nameplate.i_rated_a):
            return "nameplate I_N unknown — the over-current trip cannot be armed (R12)"
        if self._cal_refusal:
            return (f"CT calibration refused ({self._cal_refusal}) — current reads as NaN, so the "
                    "over-current trip cannot fire. Calibrate (no motor loaded) first (R12)")
        return None

    def _safety_check(self, s: SlowSample, age: AgeSample | None, i_true: float) -> None:
        r = self.relays
        if not (r and getattr(r, "motor_on", False) and getattr(r, "energised_at", None) is not None) \
                or self.safety.latched:
            return
        from time import monotonic

        from ..config import PZEM_FRESH_AGE_MS
        fresh = age is None or 0 <= age.i_age_ms <= PZEM_FRESH_AGE_MS
        why = self.safety.check(since_on_s=monotonic() - r.energised_at, i_a=i_true, i_fresh=fresh,
                                temps_c=(s.T_fan, s.T_shaft, s.T_cable),
                                i_rated_a=self.nameplate.i_rated_a)
        if not why and self.sweep_v_ceiling is not None:
            v_fresh = age is None or 0 <= age.v_age_ms <= PZEM_FRESH_AGE_MS
            chk = sweep_check(v=s.V if v_fresh else float("nan"), i_a=float("nan"),
                              v_ceiling=self.sweep_v_ceiling, i_prev_step_a=None)
            why = chk[1] if chk else None
        if why:
            self.trip(why)

    def trip(self, why: str) -> None:
        """Open the SSR now, stop the step, latch, record (R7). Also called by
        the sweep wizard for its own conditions (D-210)."""
        if not self.safety.latched:
            self.safety.reason = why
        if self.relays:
            self.relays.motor_deenergise()
        self.thermal.note_de_energised()
        if self.engine.energised:
            self.engine.abort_energise()
        self.stopwatch.stop()
        stamp = datetime.now(KKTC_TZ).isoformat(timespec="milliseconds")
        self.mf.log(f"SAFETY TRIP (D-209): {why}")
        p = self.mf.base / "trip.json"
        try:
            log = json.loads(p.read_text()) if p.exists() else []
        except ValueError:
            log = []
        log.append({"at": stamp, "reason": why, "step": getattr(self.engine.step, "name", str(self.engine.step))})
        p.write_text(json.dumps(log, indent=2))
        self.trip_banner.setText(f"SAFETY TRIP — SSR OPENED at {stamp[11:19]}\n{why}\n"
                                 "The motor cannot be switched on until you press Reset.")
        self.trip_banner.show(); self.btn_trip_reset.show()
        self.order.warn("SAFETY TRIP — motor switched OFF. Check the motor, then Reset.")

    def reset_trip(self) -> None:
        if self.safety.latched:
            self.mf.log(f"safety trip reset by operator (was: {self.safety.reason})")
        self.safety.reset()
        self.trip_banner.hide(); self.btn_trip_reset.hide()

    def feed_slow(self, s: SlowSample, age: AgeSample | None = None) -> None:
        """Called for every VALID slow sample (5 Hz). D-141: `age` is the
        sample's own D-112 A line (None = legacy firmware / dropped A)."""
        # PC-side corrections. D-116: refused calibration → NaN (R3: not
        # measured is not zero); the raw I/P survive in the black-box log.
        if self._cal_refusal:
            i_true = p_true = float("nan")
        else:
            i_true = correct_current(s.I_pzem, self.cal)
            p_true = correct_power(s.P, self.cal)
        self._safety_check(s, age, i_true)    # D-209: runs even while paused
        if self._paused: return

        # Periodic snapshot to central.log (every 5 s) so operators / reviewers
        # can see what the app is actually reading at any time by tailing the log.
        # Kept sparse (0.2 Hz) so we don't dwarf other log entries.
        from time import monotonic as _mono
        if not hasattr(self, "_last_snap_ms"):
            self._last_snap_ms = 0.0
        _now = _mono()
        if _now - self._last_snap_ms >= 5.0:
            self._last_snap_ms = _now
            import logging as _lg
            _lg.getLogger("tpqi.sensors").info(
                f"V={s.V:.1f}V I={i_true:.3f}A P={p_true:.2f}W PF={s.PF:.2f} "
                f"HZ={s.HZ:.1f} "
                f"T_fan={s.T_fan:.1f} T_shaft={s.T_shaft:.1f} T_cable={s.T_cable:.1f} TAMB={s.TAMB:.1f}"
            )

        # thermal update
        self._last_tamb = s.TAMB
        amb = self._ambient_now()
        self.thermal.feed_temps(s.T_fan, s.T_shaft, s.T_cable, float("nan") if amb is None else amb)
        self._last_temps = (s.T_fan, s.T_shaft, s.T_cable, s.TAMB)

        # sensor panel
        self.t_V.set(f"{s.V:.1f}",  _v_note(s.V))
        self.t_I.set(f"{i_true:.2f}", _i_note(i_true, self.nameplate.i_rated_a or 0.0),
                     colour=_i_colour(i_true, self.nameplate.i_rated_a or 0.0))
        self.t_P.set(f"{p_true:.0f}")
        self.t_PF.set(f"{s.PF:.3f}", _pf_note(s.PF))
        self.t_HZ.set(f"{s.HZ:.2f}")
        self.t_T1.set(f"{s.T_fan:.1f}", _t_note(s.T_fan))
        self.t_T2.set(f"{s.T_shaft:.1f}", _t_note(s.T_shaft))
        self.t_T3.set(f"{s.T_cable:.1f}", _t_note(s.T_cable))
        self.t_TA.set(f"{s.TAMB:.1f}" if math.isfinite(s.TAMB) else
                      (f"{amb:.1f} (day start)" if amb is not None else "—"))
        # D-95: FLOW / FLOWPULSES tiles retired; the flow meter has been
        # removed from the project. Pump-condition data now comes from
        # the Pump Test manual dialog (see main._open_pump_test_dialog).
        self.t_FL.set("—")
        self.t_FP.set("—")

        # feed state machine
        step = self.engine.step
        on = self.engine.energised   # D-136: no rows while the motor is off (frozen-t_s rows)
        if step == Step.COLD_PF and on:
            pf_cap = self.engine.feed_coldstart_sample(
                i_true, s.PF, 0, pf_age_ms=None if age is None else age.pf_age_ms,
                i_age_ms=None if age is None else age.i_age_ms)
            self._coldstart_rows.append([
                self.stopwatch.elapsed(), s.V, i_true, p_true, s.PF,
                s.T_fan, s.T_shaft, s.T_cable])
            if pf_cap is not None:
                self._defer(lambda: self._on_pf_captured(pf_cap))
        elif step == Step.HOT_NOLOAD and on:
            from ..config import PZEM_FRESH_AGE_MS
            i_fresh = age is None or 0 <= age.i_age_ms <= PZEM_FRESH_AGE_MS
            steady, i_nl = self.engine.feed_noload_sample(i_true, fresh=i_fresh)
            self._noload_rows.append([
                self.stopwatch.elapsed(), s.V, i_true, p_true, s.PF,
                s.T_fan, s.T_shaft, s.T_cable, "steady" if steady else "settling"])
            elapsed = self.stopwatch.elapsed()
            from ..config import NL_MIN_S
            if i_nl is not None:
                self._defer(lambda: self._on_inl_captured(i_nl))
                self._inl_this_run = True
            if getattr(self, "_inl_this_run", False):
                # Auto-stop once we have I_NL AND the motor has run long enough
                # to be past spin-up transients. D-179: checked on EVERY sample —
                # I_NL is returned once, and on the rig it came at ~7 s, before
                # NL_MIN_S (8 s), so the stop never fired and the motor ran to
                # the 60 s safety timeout ("No stable I detected").
                if elapsed >= NL_MIN_S:
                    self._defer(lambda: self._auto_stop_noload("captured"))
            else:
                # Hard safety cap — motor never reaches steady I: stop after
                # NL_MAX_S so it doesn't sit at rated voltage indefinitely.
                from ..config import NL_MAX_S
                if elapsed >= NL_MAX_S:
                    self._defer(lambda: self._auto_stop_noload("timeout"))
        elif step == Step.HOT_OPERATIONAL and on:
            self._op_rows.append([
                self.stopwatch.elapsed(), s.V, i_true, p_true, s.PF,
                s.T_fan, s.T_shaft, s.T_cable])
            # temperature alert
            if max(s.T_fan, s.T_shaft, s.T_cable) > 130.0:
                self.order.warn("Housing over 130 °C — DE-ENERGISE and let cool.")
        elif step == Step.HOT_CYCLING and self._cyc_state and self._cyc_state.phase == "on":
            # Log inrush window and ON-phase samples for cycling test
            from time import monotonic
            t_on = monotonic() - self._cyc_state.phase_started_at
            row = {"t": t_on, "V": s.V, "I": i_true, "P": p_true,
                    "PF": s.PF}
            if t_on * 1000 < CYCLING_INRUSH_MS:
                self._cyc_state.inrush_samples.append(row)
            self._cyc_state.on_samples.append(row)
            self._cyc_rows.append([
                self._cyc_state.cycle_idx, t_on, s.V, i_true, p_true, s.PF,
                s.T_fan, s.T_shaft, s.T_cable])
        elif step == Step.HOT_PUMP:
            # D-95: FLOW/FLOWPULSES columns removed from raw_pump.csv.
            # The live HOT_PUMP step is now inert on this rig (no flow
            # meter). Pump-condition data comes from the manual
            # Pump Test dialog → pump_condition.json. Kept in-place
            # for backward compatibility with any pre-D-95 raw_pump.csv
            # files a replay pass may still consume.
            self._pump_rows.append([
                self.stopwatch.elapsed(), s.V, i_true, p_true, s.PF,
                s.T_fan, s.T_shaft, s.T_cable,
                self._pump_phase or "?"])
            row = {"V": s.V, "I": i_true, "P": p_true, "PF": s.PF}
            if self._pump_phase == "closed":
                self._pump_closed_samples.append(row)
            elif self._pump_phase == "open":
                self._pump_open_samples.append(row)
            if self.engine.deadhead_over_limit():
                self.order.warn(
                    f"Dead-head over {PUMP_DEADHEAD_CAP_S:.0f} s — OPEN THE VALVE.")

        # "no motor" guard
        if self.engine.check_no_motor(i_true):
            self.order.warn("No motor current detected — is it connected?")

    def feed_age(self, a: AgeSample) -> None:
        """D-112: push per-field PZEM ages onto the sensor tiles.
        The five PZEM-sourced tiles get individual staleness badges;
        others (T_fan/T_shaft/T_cable/TAMB, mic/vibration) are
        read fresh each tick so their age is effectively 0 and they
        are not shown per-field."""
        self.t_V.set_age(a.v_age_ms)
        self.t_I.set_age(a.i_age_ms)
        self.t_P.set_age(a.p_age_ms)
        self.t_PF.set_age(a.pf_age_ms)
        self.t_HZ.set_age(a.hz_age_ms)

    def feed_vib_rms(self, rms_mm_s: float | None, why: str = "") -> None:
        self._last_vib_rms = rms_mm_s
        if rms_mm_s is None:                 # D-176: frozen / failed MPU — not a measurement
            self.t_VIB.set("—", why or "MPU not measuring", colour="#d9534f")
            if self.engine.step == Step.HOT_INSTALLATION and self._inst_phase:
                self._inst_vib_failed += 1
            return
        # D-189: the value is a_rms/(2π·50 Hz) (EQ-36, UNSOURCED approximation),
        # NOT an ISO 10816 velocity (a 100 Hz stream cannot measure the
        # 10–1000 Hz band) — so no ISO healthy/investigate/danger colouring.
        # Compare motors by rank and by the bolted/finger-tight RATIO.
        self.t_VIB.set(f"{rms_mm_s:.2f}", "index — not ISO mm/s (EQ-36)", colour="#8fbcff")
        # Feed installation-test buffer (Sub-D)
        if self.engine.step == Step.HOT_INSTALLATION and self._inst_phase in ("anchored", "unanchored"):
            from time import monotonic

            from ..config import INSTALL_SETTLE_S
            if monotonic() - self._inst_phase_started >= INSTALL_SETTLE_S:   # D-180: not spin-up
                self._inst_vib_samples.append(rms_mm_s)

    # ─────────── step actions ───────────
    def _primary_action(self):
        s = self.engine.step
        if s == Step.COLD_RESISTANCE:
            self._prompt_resistance()
        elif s == Step.COLD_PF:
            self._start_cold_pf()
        elif s == Step.COLD_PI:
            self._start_pi()
        elif s == Step.HOT_NOLOAD:
            self._start_noload()
        elif s == Step.HOT_OPERATIONAL:
            self._start_operational()
        elif s == Step.HOT_CYCLING:
            self._start_cycling()
        elif s == Step.HOT_INSTALLATION:
            self._start_installation()
        elif s == Step.HOT_PUMP:
            self._start_pump_closed()
        elif s == Step.HOT_SUB_B_EFFICIENCY:
            self._confirm_sub_b()
        elif s == Step.DONE:
            self._finish()

    def _secondary_action(self):
        # Skip / stop depending on step
        s = self.engine.step
        if s == Step.COLD_RESISTANCE:
            self._enter_r_manually()
        elif s == Step.COLD_PI:
            if self._ask_skip_reason("megger", "Megger"):
                self._skip_pi()
        elif s == Step.HOT_NOLOAD:
            self._stop_noload()
        elif s == Step.HOT_OPERATIONAL:
            self._stop_operational()
        elif s == Step.HOT_CYCLING:
            if self._ask_skip_reason("cycling", "Cycling"):
                self._skip_cycling()
        elif s == Step.HOT_INSTALLATION:
            if self._ask_skip_reason("installation", "Sub-D installation test"):
                self._skip_installation()
        elif s == Step.HOT_PUMP:
            self._pump_next_phase()
        elif s == Step.HOT_SUB_B_EFFICIENCY:
            self._skip_sub_b()

    def _tpqi_payload(self) -> dict:
        """D-192: tpqi.json content = TPQI result + MC/GUM uncertainty block."""
        from ..uncertainty import uncertainty_block
        t = self.engine.ctx.tpqi
        d = t.as_dict()
        i = t.inputs
        d["uncertainty"] = uncertainty_block(i.get("R_meas_ohm"), i.get("R_nominal_ohm"), i.get("I_NL_A"),
                                             i.get("I_FL_A"), i.get("PF_steady_state"), self.pzem_source)
        return d

    def _ask_skip_reason(self, key: str, label: str) -> bool:
        """D-188: a protocol step may be skipped only with a typed reason; it is
        printed on the report as 'INCOMPLETE — <step> skipped: <reason>'."""
        text, ok = QInputDialog.getText(
            self, f"Skip {label}?",
            f"Why is '{label}' skipped? (required — printed on the report as\n"
            f"'INCOMPLETE — {key} skipped: <reason>')")
        if ok and record_skip(self.mf, key, text):
            self.mf.log(f"Protocol: {key} skipped — {text.strip()}")
            return True
        self.mf.log(f"Protocol: {key} skip cancelled (no reason given) — step stays required")
        return False

    # ---- COLD: resistance
    def _prompt_resistance(self):
        """Multimeter-only path per D-78 (INA226 R-test banned by D-77)."""
        self._enter_r_manually()

    def _enter_r_manually(self):
        # Prefill with the previously captured value if any (so the operator
        # sees their last entry and can adjust rather than retype from scratch).
        default_r = self.engine.ctx.r_meas_ohm or 10.0
        r, ok = QInputDialog.getDouble(
            self, "Winding resistance — multimeter",
            "Measured resistance with your multimeter (Ω):\n\n"
            "Bounds 0.5–100 Ω.",
            default_r, 0.5, 100.0, 2)
        if not ok: return
        self._commit_resistance(r, source="multimeter")

    # ── click-to-edit handlers from the left-panel checklist ──
    def _redo_resistance(self):
        """Click on the R row: edit the stored value in place (no step change)."""
        current = self.engine.ctx.r_meas_ohm
        if current is None:
            return  # not entered yet — nothing to redo
        r, ok = QInputDialog.getDouble(
            self, "Edit winding resistance",
            f"Current value: {current:.2f} Ω\n\nEnter a new resistance (Ω):",
            float(current), 0.5, 100.0, 2)
        if not ok:
            return  # cancelled — keep the old value
        self.engine.edit_r_meas(r)
        self.mf.write_json("raw_resistance.json",
                            {"R_meas_ohm": r, "source": "manual_edit",
                             "temps_at_entry_c": self._temps_at_entry()},
                            allow_overwrite=True)
        self.mf.log(f"Resistance edited via checklist click: {r:.3f} Ω "
                    f"(was {current:.3f})")
        self.row_R.set_state("done", f"R = {r:.2f} Ω  (edited)")
        self._auto_refresh_derived_files(reason=f"R_meas edited to {r:.3f} Ω (was {current:.3f})")

    def _redo_pi(self):
        """Click on the megger row: re-enter R@1 min and R@3 min (D-177).
        Works whether or not a prior reading was captured."""
        # Reuse the same three-way radio dialog the main flow uses so the
        # operator can choose Over-range / Number / Dead-short consistently.
        r1 = self._ask_megger_reading(
            "Edit megger — R@1 min",
            "New Meco-G reading at t = 1 min:\n"
            "· '0' → Dead short (grounded winding)\n"
            "· '1' / OL → Over range (default; typical for a healthy motor)\n"
            "· Any number → real MΩ")
        if r1 is None:
            return
        r3 = self._ask_megger_reading(
            "Edit megger — R@3 min",
            "New Meco-G reading at t = 3 min (same rules as R@1 min):")
        if r3 is None:
            return
        from ..pi_test import compute_ir_check
        try:
            result = compute_ir_check(r1[0], r3[0], r1_over=r1[1], r3_over=r3[1],
                                      p_rated_kw=self.nameplate.p_rated_kw)
        except Exception as e:
            QMessageBox.warning(self, "Megger reading rejected", str(e)); return
        # ctx attribute is `pi_result`, NOT `pi_test`.
        self.engine.ctx.pi_result = result
        self.mf.write_json("pi_test.json", result.as_dict(), allow_overwrite=True)
        self.mf.log(f"Megger edited via checklist click — {result.verdict}")
        self.row_PI.set_state("done", _megger_row(result.as_dict()))
        self._auto_refresh_derived_files(
            reason=f"megger edited via checklist → {result.band}")

    def _redo_step(self, target_step: Step, needs_energise: bool = False):
        """Rewind the state machine to `target_step` so the operator can re-run
        that measurement. Blocked with a confirmation if it would re-energise
        the motor."""
        # If we're already on that step, nothing to do.
        if self.engine.step == target_step:
            return
        msg = ("Re-run this test?<br><br>"
               "This will rewind the checklist to that step. Any prior data "
               "for it is kept until you overwrite it.")
        if needs_energise:
            msg += ("<br><br><b>The test will re-energise the motor at wall "
                    "voltage.</b> Confirm the workshop switch and safety before "
                    "starting.")
        r = QMessageBox.question(self, "Redo test", msg)
        if r != QMessageBox.StandardButton.Yes:
            return
        self.engine.jump_to_step(target_step)
        self.mf.log(f"Operator jumped back to {target_step.name} via checklist click")

    def _redo_sub_b_info(self):
        """Sub-B is auto-derived from pump data — clicking it tells the operator
        what to re-run instead."""
        QMessageBox.information(self, "Sub-B efficiency",
            "Sub-B η is auto-computed from the pump run. To update it, click "
            "the 'Pump run' row above and re-run that test with fresh bar / clamp readings.")

    # INA226 R-measurement path removed per D-78 (D-77 destroyed the hardware
    # and the discharge physics is unsafe for cap-run motors — the entire
    # motor population this workshop rewinds).

    def _temps_at_entry(self) -> dict:
        """D-154: probe temperatures when R was entered (a cold winding is
        referred to a temperature, IEEE 118). NaN/absent → None (R3)."""
        t = getattr(self, "_last_temps", None)
        names = ("T_fan", "T_shaft", "T_cable", "TAMB")
        return {n: (None if t is None or not math.isfinite(v) else round(v, 2))
                for n, v in zip(names, t or (float("nan"),) * 4)}

    # ---- D-155: ambient — firmware TAMB if present, else the operator's entry
    def _load_ambient(self) -> float | None:
        try:
            d = json.loads((self.mf.base / "ambient.json").read_text(encoding="utf-8"))
            return float(d["entries"][-1]["ambient_c"])
        except (FileNotFoundError, KeyError, IndexError, ValueError, TypeError):
            return None

    def _ambient_now(self) -> float | None:
        """Firmware TAMB if a sensor exists; else today's MAX6675 day-start
        ambient (D-155); else the operator's thermometer entry; else None."""
        if math.isfinite(self._last_tamb):
            return float(self._last_tamb)
        day = self._day_ambient() if self._day_ambient else None
        return day if day is not None else self._ambient_c

    def _ask_ambient(self) -> bool:
        txt, ok = QInputDialog.getText(
            self, "Workshop ambient",
            "Today's ambient could not be taken from the MAX6675 probes at day start\n"
            "(see raw/YYYYMMDD_ambient.json for why). Read the room thermometer\n"
            "next to the motor and enter °C:")
        if not ok:
            return False
        try:
            v = float(txt.replace(",", "."))
        except ValueError:
            QMessageBox.warning(self, "Workshop ambient", f"Not a number: {txt!r}")
            return False
        if not -10.0 <= v <= 60.0:
            QMessageBox.warning(self, "Workshop ambient", f"{v} °C is outside −10…60 °C.")
            return False
        p = self.mf.base / "ambient.json"
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            d = {"entries": []}
        d["entries"].append({"ambient_c": v, "source": "operator room thermometer",
                             "entered_at": datetime.now(KKTC_TZ).isoformat(timespec="seconds")})
        self.mf.write_json("ambient.json", d, allow_overwrite=True)     # history kept (R7)
        self.mf.log(f"Ambient entered by operator: {v:.1f} °C")
        self._ambient_c = v
        return True

    def _housing_max(self) -> float:
        """Hottest valid housing probe, NaN if none (was max(... or (25.0,)))."""
        v = [t for t in self.thermal._latest_temps if math.isfinite(t)]
        return max(v) if v else float("nan")

    def _commit_resistance(self, r_ohm: float, source: str, extra: dict = None):
        self.engine.resistance_captured(r_ohm)
        payload = {"R_meas_ohm": r_ohm, "source": source, "temps_at_entry_c": self._temps_at_entry()}
        # D-190 (F5): which winding — S_Ra compares like with like only if
        # R_nominal is the same winding (motor #3: R* 1.79 suggests not).
        w, ok = QInputDialog.getItem(
            self, "Which winding?", "Which winding did you measure?",
            ["main (run) winding", "auxiliary (start) winding", "unknown"], 0, False)
        payload["winding"] = w if ok else "unknown"
        if extra: payload.update(extra)
        self.mf.write_json("raw_resistance.json", payload)
        self.mf.log(f"Resistance captured ({source}) — R_meas = {r_ohm:.3f} Ω")
        self.row_R.set_state("done", f"R = {r_ohm:.2f} Ω  ({source})")
        self.row_PF.set_state("active")

    # ---- COLD-start PF
    def _start_cold_pf(self):
        if self._refuse_if_uncalibrated():
            return
        # operator confirmation required in addition to the sensor gate
        r = QMessageBox.question(
            self, "Confirm cold state",
            "Has the motor been switched OFF for a long time (≥15 min)\n"
            "AND is the housing near room temperature?")
        if r != QMessageBox.StandardButton.Yes:
            return
        if self._ambient_now() is None and not self._ask_ambient():
            return
        self.thermal.confirm_operator_ok()
        ok, why = self.engine.start_coldstart_pf()
        if not ok:
            QMessageBox.warning(self, "Cold gate", why); return
        self.stopwatch.reset(); self.stopwatch.start()
        self.order.energise("ENERGISE the motor NOW. Do NOT unplug until told.")
        self.btn_primary.setText("Cancel")
        self.btn_primary.clicked.disconnect(); self.btn_primary.clicked.connect(self._cancel_pf)

    def _flush_rows(self, name: str, rows: list) -> None:
        """D-118: append only the rows of `rows` not yet on disk, so a row is
        written exactly once however many times a step-end or E-stop flush
        runs. Buffers are cumulative and cleared in place on a step restart;
        the identity check on the last flushed row detects that clear (a
        count alone would skip the new rows)."""
        done, last = self._flushed.get(name, (0, None))
        if done and (len(rows) < done or rows[done - 1] is not last):
            done = 0                      # buffer was cleared and refilled
        if len(rows) > done:
            self.mf.append_csv(name, _CSV_HEADERS[name], rows[done:])
        self._flushed[name] = (len(rows), rows[-1] if rows else None)

    def _on_pf_captured(self, pf: float):
        self.stopwatch.stop()
        self.order.de_energise(f"UNPLUG the motor now. PF captured = {pf:.3f}.")
        # save raw slice
        self._flush_rows("raw_coldstart.csv", self._coldstart_rows)
        self.engine.stop_coldstart()
        self.row_PF.set_state("done",
            f"PF = {pf:.3f} @ {self.engine.ctx.pf_capture_time_s} s")
        self.row_NL.set_state("active")
        self.btn_primary.setText("Start")
        try: self.btn_primary.clicked.disconnect()
        except TypeError: pass
        self.btn_primary.clicked.connect(self._primary_action)

    def _cancel_pf(self):
        # D-136: Cancel used to leave the SSR ON and the capture armed.
        self.engine.abort_energise()
        self._flush_rows("raw_coldstart.csv", self._coldstart_rows)   # keep the attempt (R7)
        self.stopwatch.stop()
        self.order.info("Cold-PF cancelled. Try again when the motor is truly cold.")
        self.btn_primary.setText("Start")
        try: self.btn_primary.clicked.disconnect()
        except TypeError: pass
        self.btn_primary.clicked.connect(self._primary_action)

    # ---- COLD_PI  (deviation D-10)  ---------------------------------------
    def _s_ra_so_far(self):
        """S_Ra is computable as soon as R_meas is entered — we don't need the
        full TPQI (which requires I_NL from no-load)."""
        from ..tpqi import score_ra
        c = self.engine.ctx
        if c.r_meas_ohm and c.r_nominal_ohm:
            return score_ra(c.r_meas_ohm, c.r_nominal_ohm)
        return None

    def _start_pi(self):
        # 1) Ask about TPQI-based recommendation using S_Ra alone (I_NL not
        #    known yet — no-load happens after PI in the COLD block).
        s_ra = self._s_ra_so_far()
        band = "?" if s_ra is None else ("HIGH" if s_ra >= 71 else ("LOW" if s_ra < 40 else "MED"))
        _, why = recommend_pi(band, s_ra)

        # 2) SAFETY warning — sensor disconnect protocol
        msg = QMessageBox(self)
        msg.setWindowTitle("Megger (winding intact check) — sensor safety")
        msg.setIcon(QMessageBox.Icon.Warning)
        msg.setText(
            f"<b>{why}</b><br><br>"
            "<span style='color:#d9534f'>⚠  1000 V DC will destroy any sensor "
            "whose ground touches the motor housing.</span><br><br>"
            "Before continuing, physically disconnect:<br>"
            "&nbsp;&nbsp;•  All 3 MAX6675 thermocouple probes (unclip from housing)<br>"
            "&nbsp;&nbsp;•  PZEM AC leads at the motor terminal block<br>"
            "&nbsp;&nbsp;•  Hall sensor if physically close to the terminals<br><br>"
            "MPU6050s can stay bolted — mechanical mount only.<br><br>"
            "Connect the Meco-G megohmmeter to the winding terminals, "
            f"set test voltage to <b>{PI_TEST_VOLTAGE_V} V DC</b>, and confirm below."
        )
        msg.setStandardButtons(
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        msg.button(QMessageBox.StandardButton.Yes).setText("Sensors disconnected — start countdown")
        if msg.exec() != QMessageBox.StandardButton.Yes:
            return

        # 3) Enter countdown mode
        from time import monotonic
        self._pi_started_at = monotonic()
        self._pi_r1 = None; self._pi_r3 = None
        self.stopwatch.reset(); self.stopwatch.start()
        self.order.info(f"Megger in progress — countdown to R@1 min ({PI_ABSORPTION_S} s).")
        self.btn_primary.setText("Enter R@1 min")
        self.btn_secondary.setText("Cancel PI")
        try: self.btn_primary.clicked.disconnect()
        except TypeError: pass
        self.btn_primary.clicked.connect(self._pi_enter_r1)

    def _pi_enter_r1(self):
        r = self._ask_megger_reading(
            "R@1 min",
            "Meco-G reading at t = 1 min:\n\n"
            "· Probes shorted → display shows '0' → choose 'Dead short'.\n"
            "· Probes open / normal insulation → display shows '1' or 'OL' "
            "→ choose 'Over range (OL / infinity)'.\n"
            "· A real MΩ number → type it below.")
        if r is None: return
        self._pi_r1 = r
        txt = f"≥ {r[0]:g} MΩ (over range)" if r[1] else f"{r[0]:.2f} MΩ"
        self.mf.log(f"Megger: R@1min = {txt}")
        self.order.info(f"R@1 min = {txt} recorded. "
                         f"Keep testing to R@3 min ({IR_SECOND_READING_S} s from start).")
        self.btn_primary.setText("Enter R@3 min")
        try: self.btn_primary.clicked.disconnect()
        except TypeError: pass
        self.btn_primary.clicked.connect(self._pi_enter_r3)

    def _pi_enter_r3(self):
        r = self._ask_megger_reading(
            "R@3 min",
            "Meco-G reading at t = 3 min:\n\n"
            "Same rules as R@1 min ('0' = short, '1'/'OL' = over range, "
            "number = MΩ).")
        if r is None: return
        self._pi_r3 = r
        if self._pi_r1 is None:
            return
        try:
            result = compute_ir_check(self._pi_r1[0], r[0], r1_over=self._pi_r1[1],
                                      r3_over=r[1], p_rated_kw=self.nameplate.p_rated_kw)
        except ValueError as e:
            QMessageBox.warning(self, "Bad megger reading", str(e)); return
        self.stopwatch.stop()
        # Rewire the primary button to the default _primary_action BEFORE we
        # advance the state, so _render_step's new label sticks.
        try: self.btn_primary.clicked.disconnect()
        except TypeError: pass
        self.btn_primary.clicked.connect(self._primary_action)
        self.mf.write_json("pi_test.json", result.as_dict(), allow_overwrite=True)
        self.mf.log(f"Megger complete — {result.verdict}")
        self.row_PI.set_state("done", _megger_row(result.as_dict()))
        # Advance — this triggers _render_step which sets button text properly.
        self.engine.record_pi(result)
        self.order.info(result.verdict + "\n\nReconnect the sensors before continuing.")

    def _skip_pi(self):
        self.stopwatch.stop()
        self._pi_started_at = None
        # Restore normal primary click handler
        try: self.btn_primary.clicked.disconnect()
        except TypeError: pass
        self.btn_primary.clicked.connect(self._primary_action)
        self.engine.skip_pi()
        self.row_PI.set_state("na", "skipped")
        self.mf.log("PI test skipped by operator")

    # ---- HOT: no-load
    def _start_noload(self):
        if self._refuse_if_uncalibrated():
            return
        from ..config import NL_MAX_S, NL_MIN_S
        r = QMessageBox.question(self, "No-load run",
            f"Run the motor at rated voltage with NO shaft load?<br><br>"
            f"• Auto-stops when current is stable (typically 10–30 s).<br>"
            f"• Minimum run time: {int(NL_MIN_S)} s (motor spin-up).<br>"
            f"• Safety timeout: {int(NL_MAX_S)} s if never stable.<br>"
            "Confirm the shaft is free and everyone is clear, then click Yes.")
        if r != QMessageBox.StandardButton.Yes:
            return
        self._noload_auto_stopped = False
        self._inl_this_run = False                                # D-179
        self.stopwatch.reset(); self.stopwatch.start()
        self._flush_rows("raw_noload.csv", self._noload_rows)   # R7: previous run's rows on disk first
        self._noload_rows.clear()
        old_inl = self.engine.ctx.i_nl_a
        self.engine.start_noload()   # engine's on_energise callback flips the SSR
        if old_inl is not None:      # D-164 (P6): a re-run replaces I_NL; the old value is kept
            self.mf.log(f"No-load re-run: previous I_NL {old_inl:.3f} A replaced "
                        "(kept in i_nl_history; its rows stay in raw_noload.csv, t_s restarts at 0)")
        self.order.energise(f"ENERGISED — auto-stops on steady state (max {int(NL_MAX_S)} s).")
        self.btn_secondary.setText("Stop (de-energise)")

    def _on_inl_captured(self, i_nl: float):
        self.order.info(f"Steady state reached. I_NL = {i_nl:.2f} A captured.")
        # D-106 (Prompt 2 §7 tripwire): I_NL / I_FL published range for
        # residential single-phase motors is 0.20 - 0.70 (Fitzgerald
        # ch 6.3, Veinott ch 11). Motor #1's 0.89 slipped past the
        # entire pipeline until Prompt 2's physics-bounds sweep caught
        # it. Warn AT CAPTURE so the operator sees it before the score
        # is written.
        i_fl = float(self.nameplate.i_rated_a or 0.0)
        if i_fl > 0:
            ratio = i_nl / i_fl
            if not (0.20 <= ratio <= 0.70):
                where = "below 0.20" if ratio < 0.20 else "above 0.70"
                QMessageBox.warning(self, "I_NL / I_FL out of typical band",
                    f"Captured I_NL = {i_nl:.2f} A ; nameplate I_FL = "
                    f"{i_fl:.2f} A ; ratio = {ratio:.2f} ({where}).\n\n"
                    "Single-phase residential motors typically sit in "
                    "0.20-0.70 (Fitzgerald ch 6.3, Veinott ch 11).\n\n"
                    "Likely causes for a HIGH ratio: stuck centrifugal "
                    "switch (start cap still connected), shorted stator "
                    "turns (few), or air-gap eccentricity. Consider a "
                    "diagnostics pass BEFORE calling the score final.")
                self.mf.log(f"I_NL/I_FL tripwire fired: ratio={ratio:.2f} "
                             f"({where}) — see D-106.")

    def _auto_stop_noload(self, reason: str):
        """Called from feed_slow when we've either captured I_NL past the min
        run-up window, or hit the safety timeout. De-energises the SSR, then
        advances to Operational (tachometer prompt removed, D-201)."""
        # Guard against double-fire (feed_slow ticks at 5 Hz).
        if getattr(self, "_noload_auto_stopped", False):
            return
        self._noload_auto_stopped = True
        # De-energise via the engine (D-136: the engine must know the motor is off).
        self.engine.abort_energise()
        self.stopwatch.stop()
        self._flush_rows("raw_noload.csv", self._noload_rows)
        self._write_heating_report_from_rows("noload", self._noload_rows)
        self._write_noload_waste_from_rows(self._noload_rows)
        if reason == "captured":
            self.order.info(
                f"✓ Steady state reached — motor de-energised automatically. "
                f"I_NL = {self.engine.ctx.i_nl_a:.2f} A captured.")
        else:
            QMessageBox.warning(self, "No-load safety timeout",
                f"No stable I detected in {int(self.stopwatch.elapsed())} s — "
                "motor auto-de-energised for safety. Check the current tile: "
                "if it looks visually steady, you can enter I_NL manually or "
                "re-run the no-load test.")
            self.order.warn("No-load timed out. Motor OFF.")
        # D-201: the handheld-tachometer prompt (D-24) is removed — no tachometer
        # exists on this rig. ctx.rpm_noload stays None (R3); the burst analysis
        # falls back to the nameplate speed (D-168) and the v2 speed gate reports
        # NOT_ASSESSED.
        # PART E5 (D-90): mid-test hand-spin popup deleted. Operator
        # inspection is now collected pre-test via InspectionDialog. The
        # engine.ctx.hand_spin / bearing_sound / ... fields are backfilled
        # from inspection.json by main._on_nameplate_saved before this
        # test screen is constructed.
        # Advance to operational — same as the manual stop path.
        if self.engine.ctx.i_nl_a is not None:
            self.engine.stop_noload()
            self.row_NL.set_state("done",
                f"I_NL = {self.engine.ctx.i_nl_a:.2f} A")
            self.row_OP.set_state("active")
            self.order.de_energise("Motor OFF. Continue to Operational run when ready.")
        self.btn_secondary.setText("Skip")
        # Fire diagnostics with live alert now that no-load + hand-spin are in.
        self._auto_refresh_derived_files(reason="no-load completed",
                                           alert_on_new_finding=True)

    def _stop_noload(self):
        self.stopwatch.stop()
        self._flush_rows("raw_noload.csv", self._noload_rows)
        self._write_heating_report_from_rows("noload", self._noload_rows)
        self._write_noload_waste_from_rows(self._noload_rows)
        if self.engine.ctx.i_nl_a is None:
            # D-136: "Stop (de-energise)" without an I_NL used to return here
            # with the motor still energised.
            self.engine.abort_energise()
            QMessageBox.warning(self, "No steady state",
                                 "No steady state reached — I_NL not captured. Motor OFF.")
            return
        self.engine.stop_noload()
        self.row_NL.set_state("done", f"I_NL = {self.engine.ctx.i_nl_a:.2f} A")
        self.row_OP.set_state("active")
        self.order.de_energise("Motor OFF. Continue to Operational run when ready.")
        self.btn_secondary.setText("Skip")
        # PART E5 (D-90): mid-test hand-spin popup deleted. Pre-test
        # InspectionDialog now owns those fields via main._on_nameplate_saved.
        self._auto_refresh_derived_files(reason="no-load stopped manually",
                                           alert_on_new_finding=True)

    # ---- HOT: operational
    def _start_operational(self):
        if self._refuse_if_uncalibrated():
            return
        r = QMessageBox.question(self, "Operational run",
            f"Run the motor at rated voltage under normal load?<br><br>"
            f"• Fixed duration: <b>{OPERATIONAL_RUN_DEFAULT_S/60:.1f} min "
            f"({int(OPERATIONAL_RUN_DEFAULT_S)} s)</b>.<br>"
            "• Auto-stops at that time; Stop button de-energises immediately.<br>"
            "• Elapsed / remaining time shown on the order panel throughout.<br><br>"
            "Confirm the motor is safely loaded (pump connected, water in place if a pump motor) then click Yes.")
        if r != QMessageBox.StandardButton.Yes:
            return
        self.stopwatch.reset(); self.stopwatch.start()
        self._op_rows.clear()
        self.engine.start_operational()
        self.order.energise(
            f"ENERGISED — running for {int(OPERATIONAL_RUN_DEFAULT_S)} s "
            f"({OPERATIONAL_RUN_DEFAULT_S/60:.1f} min). Auto-stops when time is up.")
        self.btn_secondary.setText("Stop (de-energise)")

    def _stop_operational(self):
        self.stopwatch.stop()
        # D-137: switch off and leave the step FIRST. The waste report shows a
        # modal dialog; behind it the motor kept running past the fixed
        # duration, and the UI timer (still firing inside the modal) saw the
        # step unchanged and re-entered this method once per tick.
        self.engine.stop_operational()
        self._flush_rows("raw_operational.csv", self._op_rows)
        self._write_heating_report_from_rows("operational", self._op_rows)
        self._write_loaded_waste_from_rows(self._op_rows)
        self.row_OP.set_state("done", f"{self._op_rows[-1][0]:.0f} s logged" if self._op_rows else "")
        # D-37: operational run generates heating + waste + fresh
        # diagnostic surface — fire the engine with a live popup.
        self._auto_refresh_derived_files(reason="operational stopped",
                                           alert_on_new_finding=True)
        if getattr(self, "_coupled", False):
            self.row_PU.set_state("active")
            self.order.info("Ready for pump run.")
        else:
            self._finish()

    # ---- HOT_CYCLING (deviation D-14)  -----------------------------------
    def _start_cycling(self):
        """Kick off a cycling test — N cycles of ON/OFF, then auto-compute."""
        if self._refuse_if_uncalibrated():
            return
        r = QMessageBox.question(
            self, "Cycling test",
            f"Run {CYCLING_N_CYCLES} cycles of {CYCLING_ON_S} s ON / "
            f"{CYCLING_OFF_S} s OFF? Catches starting-capacitor drift and "
            f"bearing wear that steady-state tests miss.")
        if r != QMessageBox.StandardButton.Yes:
            return
        from time import monotonic
        self._cyc_state = CyclingRunState()
        self._cyc_rows.clear()
        # begin first cycle
        housing = self._housing_max()
        self._cyc_state.start_new_cycle(monotonic(), housing)
        self._local_energise()
        self.stopwatch.reset(); self.stopwatch.start()
        self.order.energise(
            f"Cycle 1/{CYCLING_N_CYCLES} — ENERGISE for {CYCLING_ON_S} s.")
        self.btn_secondary.setText("Abort cycling")

    def _cycling_finish_on_phase(self):
        """Called when an ON phase has run out its CYCLING_ON_S window."""
        from time import monotonic
        st = self._cyc_state
        housing = self._housing_max()
        on_duration = monotonic() - st.phase_started_at
        cycle = summarise_cycle(
            cycle_num=st.cycle_idx,
            on_samples=st.on_samples,
            inrush_samples=st.inrush_samples,
            on_duration_s=on_duration,
            housing_c_start=st._housing_start,
            housing_c_end=housing,
            start_pf_target_s=CYCLING_START_PF_S,
            steady_tail_s=CYCLING_STEADY_TAIL_S,
        )
        st.completed.append(cycle)
        st.phase = "off"
        st.phase_started_at = monotonic()
        self._local_de_energise()
        self.order.de_energise(
            f"Cycle {st.cycle_idx}/{CYCLING_N_CYCLES} OFF — resting {CYCLING_OFF_S} s.")

    def _cycling_finish_off_phase(self):
        """Called when the OFF window has elapsed."""
        from time import monotonic
        st = self._cyc_state
        if st.cycle_idx >= CYCLING_N_CYCLES:
            self._cycling_analyse_and_advance()
            return
        housing = self._housing_max()
        st.start_new_cycle(monotonic(), housing)
        self._local_energise()
        self.order.energise(
            f"Cycle {st.cycle_idx}/{CYCLING_N_CYCLES} — ENERGISE for {CYCLING_ON_S} s.")

    def _cycling_analyse_and_advance(self):
        result = compute_cycling(self._cyc_state.completed)
        self.mf.write_json("cycling_test.json", result.as_dict(), allow_overwrite=True)
        self._flush_rows("raw_cycling.csv", self._cyc_rows)
        self.mf.log(f"Cycling {result.verdict} — max drift {_pct(result.max_drift_pct)}  "
                     f"(PF {_pct(result.starting_pf_drift_pct)}, "
                     f"inrush {_pct(result.inrush_drift_pct)} — not measurable, D-143)")
        self.row_CY.set_state("done",
            f"{result.verdict} (drift {_pct(result.max_drift_pct)})")
        self.engine.record_cycling(result)
        self.stopwatch.stop()
        self._cyc_state = None
        # D-37: cycling drift feeds broken-rotor-bar / worn-bearings hypotheses.
        self._auto_refresh_derived_files(reason="cycling completed",
                                           alert_on_new_finding=True)

    def _skip_cycling(self):
        self.stopwatch.stop()
        if self._cyc_state:
            self._local_de_energise()
            self._cyc_state = None
        self.engine.skip_cycling()
        self.row_CY.set_state("na", "skipped")

    # ─────── HOT_INSTALLATION — Sub-Study D (anchored vs unanchored) ───────
    def _start_installation(self):
        r = QMessageBox.question(
            self, "Installation test (Sub-Study D)",
            "Run the installation-quality test?<br><br>"
            "Two 30-second runs at rated voltage:<br>"
            "&nbsp;&nbsp;1) Bolts TIGHT  (anchored)<br>"
            "&nbsp;&nbsp;2) Bolts FINGER-TIGHT  (unanchored)<br><br>"
            "Compares vibration + sound between the two conditions. Adds ~2 min per motor.")
        if r != QMessageBox.StandardButton.Yes:
            return
        # Ask operator to confirm bolts are TIGHT
        QMessageBox.information(
            self, "Phase 1/2 — anchored",
            "Make sure the motor mount bolts are FULLY TIGHTENED.\n"
            "Click OK, then energise the motor for 30 s.")
        from time import monotonic
        self._inst_phase = "anchored"
        self._inst_phase_started = monotonic()
        self._inst_vib_samples = []
        self._inst_vib_failed = 0
        self.stopwatch.reset(); self.stopwatch.start()
        self._local_energise()
        self.order.energise("Phase 1/2 — bolts TIGHT — ENERGISE motor for 30 s.")
        self.btn_secondary.setText("Abort installation test")

    def _installation_finish_anchored_phase(self):
        from time import monotonic
        # Median vib over the anchored phase (from MPU6050)
        vib = self._phase_vib()
        # D-180: motor OFF and phase closed BEFORE the dialog. The motor used to
        # run on while the operator typed, and the 1 Hz _tick re-entered this
        # method inside the modal dialog (stacked dialogs).
        elapsed = monotonic() - self._inst_phase_started
        n_vib = len(self._inst_vib_samples)
        self._inst_phase = "anchored_done"
        self._local_de_energise()
        # Mic: manual entry from phone SPL app (D-20 — onboard MAX9814 unreliable,
        # phone SPL apps are ±2 dB calibrated). Convert dB SPL to linear pressure
        # amplitude so the existing ratio thresholds still apply.
        db, ok = QInputDialog.getDouble(
            self, "Phase 1/2 anchored — phone SPL",
            "Type the AVERAGE dB SPL from your phone app for the anchored 30 s run\n"
            "(the 'Average' value the app reports):",
            value=65.0, min=20.0, max=140.0, decimals=1)
        if not ok:
            self._skip_installation()
            return
        mic = db_spl_to_pressure(db)   # EQ-37 (one owner: installation_test)
        housing = self._housing_max()
        self._inst_anchored = InstallationRun(
            condition="anchored", vib_rms_mm_s=vib, mic_level_adc=mic,
            duration_s=elapsed, n_samples=n_vib,
            housing_c_end=housing)

        r = QMessageBox.question(
            self, "Phase 2/2 — unanchored",
            f"Anchored data captured: vib = {_vib_txt(vib)}, phone = {db:.1f} dB SPL.<br><br>"
            "Now <b>loosen the motor mount bolts to finger-tight</b> (D-13). "
            "Motor should still sit on the rig — just don't torque the bolts.<br><br>"
            "Click Yes when the bolts are loose and you're ready to run for 30 s.")
        if r != QMessageBox.StandardButton.Yes:
            self._skip_installation()
            return
        self._inst_phase = "unanchored"
        self._inst_phase_started = monotonic()
        self._inst_vib_samples = []
        self._inst_vib_failed = 0
        self._local_energise()
        self.order.energise("Phase 2/2 — bolts LOOSE (finger-tight) — ENERGISE motor for 30 s.")

    def _installation_finish_unanchored_phase(self):
        from time import monotonic
        vib = self._phase_vib()
        elapsed = monotonic() - self._inst_phase_started          # D-180: off first
        n_vib = len(self._inst_vib_samples)
        self._inst_phase = "unanchored_done"
        self._local_de_energise()
        self.stopwatch.stop()
        # Mic: manual entry from phone SPL app (see D-20 note above).
        db, ok = QInputDialog.getDouble(
            self, "Phase 2/2 unanchored — phone SPL",
            "Type the AVERAGE dB SPL from your phone app for the unanchored 30 s run:",
            value=70.0, min=20.0, max=140.0, decimals=1)
        if not ok:
            self._skip_installation()
            return
        mic = db_spl_to_pressure(db)
        housing = self._housing_max()
        self._inst_unanchored = InstallationRun(
            condition="unanchored", vib_rms_mm_s=vib, mic_level_adc=mic,
            duration_s=elapsed, n_samples=n_vib,
            housing_c_end=housing)

        try:
            result = compute_installation(self._inst_anchored, self._inst_unanchored)
        except ValueError as e:
            QMessageBox.warning(self, "Installation test rejected", str(e))
            self._skip_installation()
            return
        self.mf.write_json("installation_test.json", result.as_dict(), allow_overwrite=True)
        self.mf.log(
            f"Installation Sub-D {result.verdict} — vib ratio "
            f"{'not measured (MPU)' if result.vib_ratio is None else f'{result.vib_ratio:.2f}'}, "
            f"sound ratio {result.sound_ratio:.2f}")
        self.row_IN.set_state("done",
            f"{result.verdict} (max ratio {result.max_ratio:.2f}×)")
        self.engine.record_installation(result)
        self._inst_phase = None
        # D-37: Sub-D ratios feed worn-bearings / eccentricity / imbalance
        # hypotheses; fire the engine with a live popup.
        self._auto_refresh_derived_files(reason="installation Sub-D completed",
                                           alert_on_new_finding=True)

    def _skip_installation(self):
        self.stopwatch.stop()
        if self._inst_phase is not None:
            self._local_de_energise()
        self._inst_phase = None
        self.engine.skip_installation()
        self.row_IN.set_state("na", "skipped")

    def _phase_vib(self) -> float | None:
        """Median of the phase's live vibration windows. D-184: None only when
        fewer than INSTALL_MIN_CLEAN_FRAC of the windows are clean (a latched
        freeze — D-176's case) or none were captured. D-176 refused on ANY
        failed window, which threw away motors #2/#3's unbolted phases over a
        single 0.2–0.4 s glitch that D-181 had already recovered."""
        from ..config import INSTALL_MIN_CLEAN_FRAC
        good, bad = len(self._inst_vib_samples), self._inst_vib_failed
        if not good or good < INSTALL_MIN_CLEAN_FRAC * (good + bad):
            self.mf.log(f"Sub-D phase vibration NOT measured — MPU failed in "
                        f"{self._inst_vib_failed} window(s), {len(self._inst_vib_samples)} good")
            return None
        if bad:
            self.mf.log(f"Sub-D phase vibration from {good} clean windows ({bad} glitched "
                        f"windows excluded, {100 * good / (good + bad):.0f} % clean)")
        return self._median(self._inst_vib_samples)

    @staticmethod
    def _median(xs):
        xs = sorted(xs)
        n = len(xs)
        if n == 0: return None
        return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2

    def _write_noload_waste_from_rows(self, rows: list) -> None:
        """Project loaded-condition waste from no-load measurements +
        nameplate + conservative research assumptions (see power_analysis.py
        and D-26)."""
        from ..power_analysis import analyse_no_load

        # D-175: only rows where the motor was really running at steady state
        # (state "steady" and finite V/I/P/PF — PF is NaN below the meter's
        # current floor, D-174). Motor #1's tail was motor-OFF rows after a
        # watchdog cut: median P 0.2 W was reported as "constant loss, η 88 %".
        def _running(r) -> bool:
            try:
                return r[8] == "steady" and all(math.isfinite(float(r[k])) for k in (1, 2, 3, 4))
            except (IndexError, ValueError, TypeError):
                return False
        ok = [r for r in rows if _running(r)]
        if len(ok) < 5:
            self.mf.log(f"No-load waste NOT computed — only {len(ok)} steady rows with the motor "
                        "running (stopped or cut early). Re-run the no-load step.")
            return
        tail = ok[-25:]
        v_med  = self._median([float(r[1]) for r in tail])
        i_med  = self._median([float(r[2]) for r in tail])
        # D-41 audit-fix #12: pass PZEM-direct P (raw col 3) in addition
        # to V/I/PF; power_analysis uses it in preference to V·I·PF.
        p_med  = self._median([float(r[3]) for r in tail])
        pf_med = self._median([float(r[4]) for r in tail])
        if not getattr(self, "_coupled", False):
            # D-182: uncoupled (the default) — report the loss, never η / kWh.
            # D-196: hottest per-probe MEDIAN (as the operational path) — one
            # thermocouple glitch must not set R_hot.
            meds = []
            for k in (5, 6, 7):
                xs = [x for x in (self._num(r[k]) for r in tail) if x is not None]   # D-200: CSV strings too
                if xs:
                    meds.append(self._median(xs))
            self._write_uncoupled_loss("noload_loss.json", "no-load", v_med, i_med, pf_med,
                                       p_med, max(meds) if meds else None)
            return
        r_cold  = self.engine.ctx.r_meas_ohm or 0.0
        i_rated = self.nameplate.i_rated_a or 0.0
        p_rated = self.nameplate.p_rated_kw or 0.0
        if r_cold <= 0 or i_rated <= 0 or p_rated <= 0:
            self.mf.log("No-load waste projection skipped — need R_meas + "
                         "nameplate I_rated + P_rated. Enter them via Edit "
                         "Nameplate then re-run.")
            return
        report = analyse_no_load(v_med, i_med, pf_med,
                                   r_cold_ohm=r_cold,
                                   i_rated_a=i_rated,
                                   p_rated_kw=p_rated,
                                   p_in_w=p_med,
                                   r_cold_temp_c=self._r_cold_temp())
        self.mf.write_json("waste_no_load.json", report.as_dict(),
                             allow_overwrite=True)
        self.mf.log(
            f"No-load waste projection — constant={report.constant_loss_w:.0f} W  "
            f"projected copper={report.projected_copper_loss_w:.0f} W  "
            f"total waste at {report.load_factor*100:.0f}% load ≈ "
            f"{report.projected_waste_w:.0f} W  "
            f"η≈{report.projected_efficiency*100:.0f}% ({report.efficiency_band})")

    @staticmethod
    def _num(x) -> "float | None":
        try:
            v = float(x)
        except (TypeError, ValueError):
            return None
        return v if math.isfinite(v) else None

    def _tpqi_v2_dict(self) -> dict:
        from ..tpqi_v2 import tpqi_v2_for_folder
        return tpqi_v2_for_folder(self.mf.base).as_dict()

    def _r_cold_temp(self):
        """D-200: probe median when R was entered (D-154) — one owner: tpqi_v2."""
        from ..tpqi_v2 import cold_r_temp
        return cold_r_temp(self.mf.base)

    def _write_uncoupled_loss(self, name, run, v, i, pf, p, t_wind):
        """D-182: one owner for the uncoupled loss report (power_analysis)."""
        from ..power_analysis import analyse_uncoupled
        try:
            rep = analyse_uncoupled(v, i, pf, p_in_w=p, r_cold_ohm=self.engine.ctx.r_meas_ohm,
                                    winding_temp_c=t_wind, p_rated_kw=self.nameplate.p_rated_kw,
                                    run=run, r_cold_temp_c=self._r_cold_temp())
        except ValueError as e:
            self.mf.log(f"Uncoupled {run} loss NOT computed — {e}")
            return None
        self.mf.write_json(name, rep.as_dict(), allow_overwrite=True)
        self.mf.log(f"Uncoupled {run} loss — P_in {rep.input_power_w:.0f} W"
                    + (f", {rep.specific_loss_w_per_kw:.0f} W/kW" if rep.specific_loss_w_per_kw else "")
                    + (f", I²R {rep.stator_copper_w:.0f} W, core+F&W {rep.core_friction_windage_w:.0f} W"
                       if rep.core_friction_windage_w is not None else "")
                    + "; η / kWh not defined (uncoupled)")
        return rep

    def _write_loaded_waste_from_rows(self, op_rows: list) -> None:
        """Waste under load = copper (I²R_hot) + constant (from no-load run)."""
        if len(op_rows) < 5:
            return
        from ..power_analysis import analyse_loaded
        # Columns (post-D-78): t_s=0, V=1, I=2, P=3, PF=4, T_fan=5, T_shaft=6, T_cable=7
        # Median over the last ~5 s of samples (skip spin-up transients).
        tail = op_rows[-min(25, len(op_rows)):]
        # D-168: medians over FINITE values only (a NaN probe — D-163 — made
        # max() order-dependent); nothing missing is replaced by 0.0 or 40 °C.
        def fmed(col: int) -> "float | None":
            vals = []
            for r in tail:
                try:
                    x = float(r[col])
                except (IndexError, ValueError, TypeError):
                    continue
                if math.isfinite(x):
                    vals.append(x)
            return self._median(vals) if vals else None
        v_med, i_med, p_med, pf_med = fmed(1), fmed(2), fmed(3), fmed(4)
        probes = [t for t in (fmed(5), fmed(6), fmed(7)) if t is not None]
        if None in (v_med, i_med, pf_med):
            self.mf.log("Loaded waste skipped — no finite V/I/PF in the operational window.")
            return
        if not probes:
            self.mf.log("Loaded waste skipped — no housing temperature: R_hot cannot be "
                        "corrected (was a 40 °C stand-in, D-168).")
            return
        t_hot = max(probes)
        if not getattr(self, "_coupled", False):
            # D-182: uncoupled (the default) — the operational run is a long
            # no-load run: all input is loss, no efficiency, no annual waste.
            rep = self._write_uncoupled_loss("operational_loss.json", "operational (uncoupled)",
                                             v_med, i_med, pf_med, p_med, t_hot)
            if rep is not None:
                QMessageBox.information(self, "Uncoupled run — losses",
                    "<br>".join(f"• {v}" for v in rep.verdicts))
            return
        r_cold = self.engine.ctx.r_meas_ohm or 0.0
        if r_cold <= 0:
            self.mf.log("Loaded waste skipped — no R_meas.")
            return
        # Constant loss = median P of the LAST no-load run (D-164: a re-run
        # replaces the earlier one; runs are split where t_s restarts).
        p_no_load = None
        try:
            nl = self.mf.base / "raw_noload.csv"
            if nl.exists():
                runs: list[list[float]] = [[]]
                last_t = None
                with nl.open() as f:
                    for line in f.readlines()[1:]:
                        c = line.strip().split(",")
                        if len(c) < 4:
                            continue
                        try:
                            t, pw = float(c[0]), float(c[3])
                        except ValueError:
                            continue
                        if last_t is not None and t < last_t:
                            runs.append([])
                        last_t = t
                        if math.isfinite(pw):
                            runs[-1].append(pw)
                ps = sorted(next((r for r in reversed(runs) if r), []))
                if ps:
                    p_no_load = ps[len(ps) // 2]
        except OSError:
            self.mf.log("raw_noload.csv unreadable — constant loss unknown")
        report = analyse_loaded(v_v=v_med, i_a=i_med, pf=pf_med,
                                 r_cold_ohm=r_cold, t_hot_c=t_hot,
                                 p_no_load_w=p_no_load,
                                 p_in_w=p_med, r_cold_temp_c=self._r_cold_temp())
        self.mf.write_json("waste_loaded.json", report.as_dict(),
                             allow_overwrite=True)
        self.mf.log(
            f"Loaded waste — P_in={report.input_power_w:.0f} W  "
            + (f"loss={report.total_loss_w:.0f} W  " if report.total_loss_w is not None
               else "loss=not computable (constant loss unknown)  ")
            + (f"η≈{report.efficiency*100:.0f}%  ({report.efficiency_band}); "
               f"~{report.wasted_kwh_per_year:.0f} kWh/yr projected."
               if report.efficiency is not None and report.wasted_kwh_per_year is not None
               else f"η not computable ({report.efficiency_band})."))
        QMessageBox.information(self, "Electrical waste — loaded run",
            "<br>".join(f"• {v}" for v in report.verdicts))

    def _write_heating_report_from_rows(self, test_kind: str, rows: list) -> None:
        """Compute + save a heating report from the collected slow-tick rows of
        a test window. Both no-load and operational append the same column
        prefix (post-D-78): t_s=0, V=1, I=2, P=3, PF=4, T_fan=5, T_shaft=6, T_cable=7, ..."""
        if len(rows) < 2:
            return                     # not enough to compute a slope
        from ..heating_reference import compute_heating_report
        try:
            t_start = float(rows[0][0]); t_end = float(rows[-1][0])
            T_fan_s = float(rows[0][5]);  T_fan_e = float(rows[-1][5])
            T_shaft_s = float(rows[0][6]);  T_shaft_e = float(rows[-1][6])
            T_cable_s = float(rows[0][7]);  T_cable_e = float(rows[-1][7])
            # TAMB isn't in the per-row payload: the measured ambient (D-155), or None
            tamb = self._ambient_now()
            report = compute_heating_report(
                test_kind, max(t_end - t_start, 0.0),
                T_fan_s, T_fan_e, T_shaft_s, T_shaft_e, T_cable_s, T_cable_e, tamb, tamb)
        except (IndexError, ValueError, TypeError) as e:
            self.mf.log(f"Heating report skipped ({test_kind}): {e}")
            return
        fname = f"heating_{test_kind}.json"
        self.mf.write_json(fname, report.as_dict(), allow_overwrite=True)
        self.mf.log(
            f"Heating report ({test_kind}) — dT1={report.dT_t_fan_c:.1f} "
            f"dT2={report.dT_t_shaft_c:.1f} dT3={report.dT_t_cable_c:.1f} °C  "
            f"peak slope={max(report.slope_t_fan_c_per_min, report.slope_t_shaft_c_per_min, report.slope_t_cable_c_per_min):.2f} °C/min")

    def _ask_megger_reading(self, title: str, prompt: str) -> "tuple[float, bool] | None":
        """Custom dialog for megohmmeter readings — handles all three cases the
        operator's Meco-G at 1000 V / 2 GΩ can display: 'OL' (probes open,
        insulation > 2 GΩ), '0' (probes shorted, insulation ≈ 0), or a real MΩ
        number in between. Returns (MΩ, over_range) or None if cancelled
        (D-177: over range is a flagged lower bound, never the displayed '1')."""
        from PyQt6.QtWidgets import QButtonGroup, QLabel, QRadioButton, QVBoxLayout

        from ..config import PI_METER_MAX_MOHM
        from ..pi_test import parse_megger_entry
        dlg = QDialog(self); dlg.setWindowTitle(title)
        v = QVBoxLayout(dlg)
        v.addWidget(QLabel(prompt))

        rb_ol = QRadioButton(f"Over range — display shows 1 / OL (≥ {PI_METER_MAX_MOHM:g} MΩ, meter max)")
        rb_val = QRadioButton("Number displayed (enter MΩ):")
        rb_zero = QRadioButton("Dead short ('0') — record as 0 MΩ")
        grp = QButtonGroup(dlg)
        grp.addButton(rb_ol); grp.addButton(rb_val); grp.addButton(rb_zero)
        rb_ol.setChecked(True)   # sensible default — most rewound motors show OL

        sp = QDoubleSpinBox()
        sp.setDecimals(2); sp.setRange(0.01, PI_METER_MAX_MOHM * 10)
        sp.setValue(100.0); sp.setSuffix(" MΩ"); sp.setEnabled(False)
        rb_val.toggled.connect(sp.setEnabled)

        v.addWidget(rb_ol); v.addWidget(rb_val); v.addWidget(sp); v.addWidget(rb_zero)

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setDefault(True)
        btns.accepted.connect(dlg.accept); btns.rejected.connect(dlg.reject)
        v.addWidget(btns)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        if rb_ol.isChecked():  return parse_megger_entry("over_range", None)
        if rb_zero.isChecked(): return parse_megger_entry("short", None)
        if sp.value() == 1.0:
            r = QMessageBox.question(self, "Megger shows '1'?",
                "On the Meco-G a lone '1' means OVER RANGE (≥ "
                f"{PI_METER_MAX_MOHM:g} MΩ), not 1 MΩ.\n\nRecord as OVER RANGE?")
            if r == QMessageBox.StandardButton.Yes:
                return parse_megger_entry("over_range", None)
        return parse_megger_entry("number", sp.value())

    def _local_energise(self) -> None:
        """UI-side helper for tests that live OUTSIDE the state machine
        (cycling, installation). Flips the SSR + notes the thermal
        gate the same way the state-machine paths do."""
        self.thermal.note_energised()
        if self.relays:
            try:
                if not self.relays.motor_energise() and getattr(self.relays, "refused_reason", None):
                    self.order.warn(f"MOTOR NOT STARTED — {self.relays.refused_reason}")
            except Exception: pass

    def _local_de_energise(self) -> None:
        self.thermal.note_de_energised()
        if self.relays:
            try: self.relays.motor_deenergise()
            except Exception: pass

    def _time_source_snapshot(self) -> dict:
        """Attach the NTP-sync state (recorded at app startup) to summary.json
        so every motor has its own audit line for how the clock was set."""
        import json
        p = self.mf.base.parent.parent / "logs" / "ntp_status.json"
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"source": "unknown", "synced": None}

    def _methodology_block(self) -> dict:
        """Kanban state + Scrum sprint number + Lean waste taxonomy pointer.
        Written into every summary.json — see docs/METHODOLOGY.md."""
        try:
            from ..methodology import methodology_block
            return methodology_block(self.mf.base)
        except Exception:
            return {}

    # ---- HOT: pump (2-state protocol, D-11 + D-12) ------------------------
    def _start_pump_closed(self):
        """Phase 1 — valve CLOSED, log SUB_B_CLOSED_WINDOW_S then move on."""
        if self._refuse_if_uncalibrated():
            return
        self.stopwatch.reset(); self.stopwatch.start()
        self._pump_rows.clear()
        self._pump_closed_samples.clear()
        self._pump_open_samples.clear()
        self._pump_phase = "closed"
        from time import monotonic
        self._pump_phase_started = monotonic()
        self.engine.start_pump()
        self.engine.note_valve_closed()
        self.order.energise(
            f"Phase 1/2 — CLOSE the valve fully. Logging {SUB_B_CLOSED_WINDOW_S} s "
            "at dead-head. (30 s hard cap.)")
        self.btn_secondary.setText("Next phase (open valve)")

    def _pump_next_phase(self):
        """Advance from CLOSED to OPEN, or stop after OPEN."""
        from time import monotonic
        if self._pump_phase == "closed":
            self._pump_phase = "open"
            self._pump_phase_started = monotonic()
            self.engine.note_valve_open()
            self.order.energise(
                f"Phase 2/2 — OPEN the valve fully. Logging {SUB_B_OPEN_WINDOW_S} s "
                "at free flow.")
            self.btn_secondary.setText("Finish pump run")
        else:
            self._stop_pump_and_compute()

    def _stop_pump_and_compute(self):
        """Wrap up pump. Save raw CSV. Compute Sub-B efficiency."""
        self.stopwatch.stop()
        self._flush_rows("raw_pump.csv", self._pump_rows)
        self.engine.stop_pump()
        self.row_PU.set_state("done", f"{len(self._pump_rows)} samples logged")

        # ---- Sub-B efficiency compute (D-11 + D-18) ----------------------
        # D-18: the rig can't be moved to the pump-test bench, so pump-side
        # P_in comes from an operator clamp-meter reading, not from PZEM.
        # We ask for I_closed, I_open, bar_closed, bar_open, flow_lpm and
        # compute P_in = V × I × PF with V=220, PF=0.80 (workshop nominal).
        i_closed, ok = QInputDialog.getDouble(
            self, "Sub-B — CLOSED valve (dead-head)",
            "Clamp-meter reading on the LIVE wire (A) at CLOSED valve.\n"
            "Wait 5-10 s after the valve change, then read the stable value.",
            5.0, 0.0, 30.0, 2)
        if not ok:
            self.engine.skip_sub_b(); self.row_SB.set_state("na", "skipped"); return
        bar_closed, ok = QInputDialog.getDouble(
            self, "Sub-B — CLOSED pressure",
            "Workshop bar-gauge reading at CLOSED valve (bar):",
            6.0, 0.0, 20.0, 2)
        if not ok:
            self.engine.skip_sub_b(); self.row_SB.set_state("na", "skipped"); return

        i_open, ok = QInputDialog.getDouble(
            self, "Sub-B — OPEN valve (free flow)",
            "Clamp-meter reading on the LIVE wire (A) at OPEN valve.\n"
            "Wait 5-10 s after the valve change, then read the stable value.",
            4.0, 0.0, 30.0, 2)
        if not ok:
            self.engine.skip_sub_b(); self.row_SB.set_state("na", "skipped"); return
        bar_open, ok = QInputDialog.getDouble(
            self, "Sub-B — OPEN pressure",
            "Workshop bar-gauge reading at OPEN valve (bar):",
            2.0, 0.0, 20.0, 2)
        if not ok:
            self.engine.skip_sub_b(); self.row_SB.set_state("na", "skipped"); return

        flow_open, ok = QInputDialog.getDouble(
            self, "Sub-B — flow rate (OPEN)",
            "Flow rate at OPEN valve (L/min).\n"
            "Either from the YF-S201 reading or a bucket-and-stopwatch measurement.",
            25.0, 0.0, 200.0, 1)
        if not ok:
            self.engine.skip_sub_b(); self.row_SB.set_state("na", "skipped"); return

        # Nominal workshop assumptions — documented in D-18
        WORKSHOP_V_NOMINAL = 220.0     # V AC
        WORKSHOP_PF_NOMINAL = 0.80     # PF for a residential SP pump motor
        p_in_closed = WORKSHOP_V_NOMINAL * i_closed * WORKSHOP_PF_NOMINAL
        p_in_open   = WORKSHOP_V_NOMINAL * i_open   * WORKSHOP_PF_NOMINAL

        try:
            sub_b = compute_sub_b(p_in_closed, bar_closed, p_in_open, bar_open, flow_open)
        except ValueError as e:
            QMessageBox.warning(self, "Sub-B error", str(e))
            self.engine.skip_sub_b(); self.row_SB.set_state("failed", str(e)); return

        self.engine.record_sub_b(sub_b)
        # Also record the manual-entry sources so the report is auditable
        payload = sub_b.as_dict()
        payload["manual_inputs"] = {
            "i_closed_a": i_closed, "i_open_a": i_open,
            "V_assumed": WORKSHOP_V_NOMINAL, "PF_assumed": WORKSHOP_PF_NOMINAL,
            "source": "clamp-meter + workshop gauge (D-18)",
        }
        self.mf.write_json("sub_b_efficiency.json", payload, allow_overwrite=True)
        self.mf.log(f"Sub-B (D-18 manual): η_combined = {sub_b.eff_combined:.1f} %  "
                     f"(I_open {i_open:.2f} A, P_in {sub_b.p_in_open_w:.0f} W, "
                     f"P_hyd {sub_b.p_hyd_w:.0f} W)")
        self.row_SB.set_state("done", f"η ≈ {sub_b.eff_combined:.1f} %")
        self.order.info(
            f"η (pump-hydraulic) = {sub_b.eff_combined:.1f} % · "
            f"P_hyd = {sub_b.p_hyd_w:.0f} W · P_in = {sub_b.p_in_open_w:.0f} W"
        )

    def _confirm_sub_b(self):
        """User pressed 'Continue' on the Sub-B review step."""
        self._finish()

    def _skip_sub_b(self):
        self.engine.skip_sub_b()
        self.row_SB.set_state("na", "skipped")
        self._finish()

    # ---- expert
    def _add_expert_grade(self):
        items = ["LOW", "MED", "HIGH"]
        item, ok = QInputDialog.getItem(self, "Mehmet's grade", "Grade:", items, 1, False)
        if not ok: return
        note, ok2 = QInputDialog.getText(self, "Mehmet's grade", "Note (optional):")
        self.mf.write_json("expert_grade.json",
            {"grade": item, "note": note if ok2 else ""}, allow_overwrite=True)
        self.row_EX.set_state("done", item + (f" — {note}" if ok2 and note else ""))

    # ---- finish
    def _build_summary_dict(self) -> dict:
        """Extracted from _finish so it can be called for the toolbar
        'Recompute from raw' action without duplicating the shape."""
        ctx = self.engine.ctx
        return {
            "motor_id": self.mf.mid.raw,
            "completed_at": datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
            "has_pump": self.nameplate.has_pump,
            # D-160: which PZEM path recorded this motor (uncertainty model choice)
            "pzem_source": self.pzem_source,
            "bearings_condition": getattr(self.nameplate, "bearings_condition", "unknown"),
            "calibration": {"dated": self.cal.dated, "n_loops": self.cal.n_loops,
                            "a": self.cal.a, "b": self.cal.b},
            "tpqi": self._tpqi_payload() if ctx.tpqi else None,
            "tpqi_v1_status": "LEGACY — not validated; superseded by tpqi_v2 (D-199)",
            "tpqi_v2": self._tpqi_v2_dict(),
            # D-31 audit: how the cold-start PF sample was time-anchored.
            "cold_start_pf_capture": {
                "pf_value": ctx.pf_steady_state,
                "capture_time_s_post_current_onset": ctx.pf_capture_time_s,
                "pf_register_age_ms": ctx.pf_capture_age_ms,   # D-158
                "onset_delay_s_ssr_to_current":     ctx.pf_onset_delay_s,
                "target_s_post_onset":              5.0,      # COLDSTART_PF_TARGET_S
                "note": ("Capture anchored to the first current the PZEM reports, not "
                          "the SSR command, per D-31. onset_delay_s is M1 → first "
                          "reported current; D-179 rig measurement: it is dominated by "
                          "the PZEM's own update (≈1.2 s refresh; relay → reading "
                          "≈2.2 s), not by SSR/motor physics, so the true time after "
                          "energising is ≈ capture time + onset_delay_s."),
            } if ctx.pf_steady_state is not None else None,
            # D-24: manual handheld tacho RPM taken at end of no-load.
            "no_load_rpm_from_tachometer": ctx.rpm_noload,
            # D-164: I_NL values replaced by a no-load re-run (audit trail)
            "i_nl_replaced_history": list(ctx.i_nl_history),
            # D-37 operator mechanical checks (hand-spin + bearing-listen)
            # D-38 operator switch/cap freshness disclosure
            # D-39 operator radial + axial play hand-checks
            "mechanical_observations": {
                "hand_spin": getattr(ctx, "hand_spin", None) or "not_checked",
                "bearing_sound": getattr(ctx, "bearing_sound", None) or "not_checked",
                "switch_caps_freshly_serviced":
                    getattr(ctx, "switch_caps_freshly_serviced", None) or "not_checked",
                "radial_play": getattr(ctx, "radial_play", None) or "not_checked",
                "axial_play": getattr(ctx, "axial_play", None) or "not_checked",
            },
            # D-37 diagnostic engine output (ranked hypotheses + reasoning)
            "diagnostics": (ctx.diagnostics_result.as_dict()
                              if getattr(ctx, "diagnostics_result", None) else None),
            "diagnostics_plain_text": (ctx.diagnostics_result.plain_text
                                          if getattr(ctx, "diagnostics_result", None) else None),
            "pi_test": ctx.pi_result.as_dict() if ctx.pi_result else None,
            "sub_b_efficiency": ctx.sub_b_result.as_dict() if ctx.sub_b_result else None,
            "cycling_test": ctx.cycling_result.as_dict() if ctx.cycling_result else None,
            "installation_test": ctx.installation_result.as_dict() if ctx.installation_result else None,
            "time_source": self._time_source_snapshot(),
            "methodology": self._methodology_block(),
            "skipped_pi": ctx.skipped_pi,
            "skipped_sub_b": ctx.skipped_sub_b,
            "skipped_cycling": ctx.skipped_cycling,
            "skipped_installation": ctx.skipped_installation,
            "completion_tag": self.mf.completion_status(getattr(self, "_coupled", False)),
            # D-188: the mandatory protocol and the band's status (FINAL only
            # when every step is done; otherwise PROVISIONAL — INCOMPLETE).
            "protocol": step_report(self.mf, getattr(self, "_coupled", False)),
            "band_status": band_status(self.mf, getattr(self, "_coupled", False)),
        }

    def _write_summary_only(self) -> None:
        """Rewrite summary.json in place using the current ctx / calibration.
        Called by the toolbar 'Recompute from raw' action; does NOT dispose
        the test screen (unlike _finish)."""
        # D-197: a recompute is not a completion — keep when/under which
        # sprint and clock the motor was finalised; stamp recomputed_at.
        d = self._build_summary_dict()
        try:
            prior = json.loads(self.mf.path("summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            prior = {}
        for k in ("completed_at", "methodology", "time_source"):
            if k in prior:
                d[k] = prior[k]
        d["recomputed_at"] = datetime.now(KKTC_TZ).isoformat(timespec="seconds")
        self.mf.write_json("summary.json", d, allow_overwrite=True)

    def _finish(self):
        # D-37: force a fresh diagnostics pass before Finalize so summary
        # gets today's ranked hypotheses (no live-alert popup here — the
        # completion dialog will show the top-3 itself).
        self._auto_refresh_derived_files(reason="finalize",
                                           alert_on_new_finding=False)
        summary = self._build_summary_dict()
        ctx = self.engine.ctx
        self.mf.write_json("summary.json", summary, allow_overwrite=True)
        if ctx.tpqi:
            self.mf.write_json("tpqi.json", self._tpqi_payload(), allow_overwrite=True)
        # PART F5: honour aborted state instead of stamping "MOTOR COMPLETE
        # — incomplete" (self-contradiction). See DEVIATIONS_LOG D-91.
        _tag = summary["completion_tag"]
        _aborts = summary.get("aborted_tests") or []
        _status = summary.get("band_status", "")
        _prefix = ("MOTOR COMPLETE" if _status.startswith("FINAL") else "MOTOR INCOMPLETE")
        _suffix = f" — {_status}" + (f"; aborted_tests[{len(_aborts)}]" if _aborts else "")
        self.mf.log(_prefix + _suffix)
        # D-104: auto-write equation_summary.md at completion so the
        # operator gets it without needing the toolbar action.
        try:
            from ..equation_summary_page import write_equation_summary_md
            write_equation_summary_md(self.mf.base)
            self.mf.log("equation_summary.md written")
        except Exception as e:  # noqa: BLE001
            self.mf.log(f"equation_summary write failed: {e!r}")
        # Rich completion message
        lines = [f"{self.mf.mid.raw} finalised."]
        if ctx.tpqi:
            lines.append(f"TPQI = {ctx.tpqi.tpqi} ({ctx.tpqi.band}) — {_status}")
        if ctx.pi_result:
            lines.append(f"PI  = {ctx.pi_result.pi} ({ctx.pi_result.band})")
        if ctx.sub_b_result:
            lines.append(f"η   ≈ {ctx.sub_b_result.eff_combined:.1f} %  (pump-hydraulic)")
        if ctx.cycling_result:
            lines.append(f"Cyc = {ctx.cycling_result.verdict}  "
                          f"(max drift {_pct(ctx.cycling_result.max_drift_pct)})")
        if ctx.installation_result:
            lines.append(f"Inst = {ctx.installation_result.verdict}  "
                          f"(max ratio {ctx.installation_result.max_ratio:.2f}×)")
        # D-37: top-3 ranked diagnostic hypotheses regardless of confidence
        dr = getattr(ctx, "diagnostics_result", None)
        if dr and dr.ranked:
            lines.append("")
            lines.append("Diagnostic findings (ordinal confidence):")
            for h in dr.ranked[:3]:
                lines.append(f"  • {h.confidence:.0f}%  {h.display_name}")
            if len(dr.ranked) > 3:
                lines.append(f"  ({len(dr.ranked)-3} more — see Data Review tab)")
        QMessageBox.information(self, "Motor complete", "\n".join(lines))
        self.finished.emit()

    # ---- pause / e-stop
    # D-89 (PART C5) — 250 Hz burst FFT
    def _trigger_burst_fft(self):
        """Send T1 to the firmware → 2 s / 250 Hz vibration burst captured to
        the daily raw vib CSV. Runs the analysis inline afterwards.

        Requires the motor to be running for a meaningful shaft-frequency signal;
        an idle-motor burst reports only the mount's mechanical noise floor
        (still a useful baseline to log).
        """
        import csv
        from datetime import datetime

        from ..config import BURST_DURATION_MS, BURST_FS_HZ, BURST_MIN_COMPLETE_FRAC, KKTC_TZ
        # D-133: was self.relay (no such attribute) → the T1 never left.
        if self.relays is None:
            QMessageBox.warning(self, "Burst trigger failed", "No relay bus (serial port not open).")
            return
        try:
            self.relays.start_burst()
        except Exception as e:
            QMessageBox.warning(self, "Burst trigger failed",
                                  f"Could not send T1 to firmware: {e}")
            return
        import time as _time
        t_trig = _time.monotonic()
        wait_ms = BURST_DURATION_MS + 500     # firmware run + settle
        QMessageBox.information(self, "Burst capturing",
            f"Firmware capturing {BURST_DURATION_MS / 1000:.0f} s @ {BURST_FS_HZ:.0f} Hz. Wait "
            f"~{wait_ms/1000:.1f} s for the samples to land in today's burst file, then "
            f"click OK to run the FFT on the most recent burst.")
        # D-174: OK pressed early used to FFT a partial burst (rig: 153 samples /
        # 0.61 s reported as a result). Wait out the rest without blocking the UI.
        left_ms = wait_ms - int(1000 * (_time.monotonic() - t_trig))
        if left_ms > 0:
            loop = QEventLoop(); QTimer.singleShot(left_ms, loop.quit); loop.exec()
        # D-133: bursts are black-boxed to <root>/raw/YYYYMMDD_burst.csv
        # (main dispatcher → RawLogger.write_burst); the motor folder is
        # <root>/data/<id>, so the root is two levels up.
        burst_csv = self.mf.base.parent.parent / "raw" / \
            f"{datetime.now(KKTC_TZ).strftime('%Y%m%d')}_burst.csv"
        if not burst_csv.exists():
            QMessageBox.warning(self, "Burst analysis skipped",
                                  f"Burst file not found: {burst_csv}. Firmware may not "
                                  f"have run the burst, or the day just rolled over.")
            return
        try:
            import numpy as np

            from ..burst_analysis import analyse_burst
            with burst_csv.open(encoding="utf-8", newline="") as fh:
                rows = list(csv.reader(fh))[1:]
            burst_axes = []
            for r in rows:
                try:
                    t_ms, ax, ay, az = (float(x) for x in r[2:6])
                except (ValueError, IndexError):
                    continue
                if burst_axes and t_ms < burst_axes[-1][0]:
                    burst_axes = []                  # t_ms restarts: a newer burst begins
                burst_axes.append([t_ms, ax, ay, az])
            n_exp = BURST_DURATION_MS * BURST_FS_HZ / 1000
            if len(burst_axes) < BURST_MIN_COMPLETE_FRAC * n_exp:   # D-174
                QMessageBox.warning(self, "Burst analysis: insufficient samples",
                                      f"Only {len(burst_axes)} burst samples "
                                      f"recovered. Expected ~{BURST_DURATION_MS * BURST_FS_HZ / 1000:.0f}. "
                                      f"Firmware may not have completed the burst.")
                return
            arr = np.array(burst_axes)
            # Magnitude axis for the FFT
            mag = np.sqrt(arr[:, 1]**2 + arr[:, 2]**2 + arr[:, 3]**2)
            # D-168/D-208: nameplate speed only (no speed sensor on the rig, R12); never a 2900 rpm guess
            rpm = self.nameplate.speed_rpm
            rpm_src = "nameplate"
            if not rpm:
                QMessageBox.warning(self, "Burst analysis skipped",
                    "Shaft speed unknown: no nameplate "
                    "RPM. Harmonic orders cannot be placed without it. The burst samples "
                    "are saved in raw/YYYYMMDD_burst.csv.")
                return
            shaft_hz = float(rpm) / 60.0
            # D-174: sample rate from the firmware's own t_ms stamps, not the
            # nominal 250 Hz (a slow loop once gave 237 Hz → every peak 5 % off).
            span_s = (arr[-1, 0] - arr[0, 0]) / 1000.0
            fs = (len(arr) - 1) / span_s if span_s > 0 else BURST_FS_HZ
            r = analyse_burst(mag, fs_hz=fs, shaft_hz=shaft_hz)
            msg = (f"Samples: {r.n_samples}, duration {r.duration_s} s, fs {fs:.1f} Hz (measured), "
                   f"Δf = {r.freq_resolution_hz:.3f} Hz, Nyquist {r.nyquist_hz:.1f} Hz\n\n"
                   f"Shaft: {shaft_hz:.1f} Hz (from {rpm_src} RPM)\n\n"
                   f"Harmonics:\n")
            for h in r.harmonics:
                m = f"measured {h.measured_hz} Hz, amp {h.amplitude}" \
                    if h.in_band else "ABOVE NYQUIST — excluded"
                msg += f"  {h.order}× expected {h.expected_hz} Hz — {m}\n"
            msg += f"\nVerdict: {r.dominant_verdict}\n\n{r.scope_note}"
            QMessageBox.information(self, "Burst FFT result", msg)
        except Exception as e:
            QMessageBox.warning(self, "Burst analysis error", str(e))

    def _toggle_pause(self):
        self._paused = not self._paused
        if self._paused:
            self.btn_pause.setText("RESUME")
            self.order.warn("PAUSED — safe to unplug and step away.")
            self.thermal.force_recheck_after_pause()
            self.mf.log("PAUSED")
        else:
            self.btn_pause.setText("PAUSE")
            self.order.info("Resumed. If you were in a COLD step, cold gate re-validates.")
            self.mf.log("RESUMED")

    def _e_stop(self):
        # Non-negotiable first: cut mains via SSR + isolate the test circuit.
        off_delivered = False
        if self.relays:
            try: off_delivered = self.relays.all_off()
            except Exception: pass
        # Then flush every buffer we know about — never silently lose data on
        # E-stop. D-118: only rows not already written at a step end.
        for name, rows in (("raw_coldstart.csv", self._coldstart_rows),
                           ("raw_noload.csv", self._noload_rows),
                           ("raw_operational.csv", self._op_rows),
                           ("raw_pump.csv", self._pump_rows),
                           ("raw_cycling.csv", self._cyc_rows)):
            try: self._flush_rows(name, rows)
            except Exception: pass
        # Installation-test data (Sub-D) needs its own summary flush
        if self._inst_anchored or self._inst_unanchored:
            try:
                self.mf.write_json("installation_test_partial.json", {
                    "anchored":   self._inst_anchored.__dict__ if self._inst_anchored else None,
                    "unanchored": self._inst_unanchored.__dict__ if self._inst_unanchored else None,
                    "note": "E-stop occurred mid-installation-test",
                }, allow_overwrite=True)
            except Exception: pass
        self.mf.log("EMERGENCY STOP triggered — motor flagged interrupted")
        # D-125: never claim the cut unless the rig received M0.
        self.order.warn("⚡  MOTOR CUT.  All buffers saved." if off_delivered or not self.relays else
                        "⚡  M0 NOT DELIVERED — UNPLUG THE MOTOR MAINS NOW (retrying). Buffers saved.")
        self.btn_primary.setEnabled(False)
        self.btn_secondary.setEnabled(False)
        # D-91 (PART F2): mandatory operator-note dialog. Writes partial_test.json.
        self._collect_abort_note("emergency_stop", "EMERGENCY STOP button")
        # Resistance step has no motor — allow user to re-enter after E-stop
        if self.engine.step == Step.COLD_RESISTANCE:
            self.btn_primary.setEnabled(True)
            self.order.info("Enter winding resistance to continue.")

    def _collect_abort_note(self, trigger_type: str, trigger_line: str) -> None:
        """D-91 (PART F2) — mandatory operator note on any pause/abort/E-stop.
        Dialog cannot be dismissed empty. Persists partial_test.json into the
        motor folder and appends the finding to summary.json's aborted_tests[]."""
        from PyQt6.QtWidgets import (
            QComboBox,
            QDialog,
            QDialogButtonBox,
            QFormLayout,
            QLabel,
            QLineEdit,
            QVBoxLayout,
        )

        from ..partial_test import (
            REASON_OPTIONS,
            RUN_AGAIN_OPTIONS,
            SEVERITY_OPTIONS,
            AbortNote,
        )
        dlg = QDialog(self)
        dlg.setWindowTitle("Abort note (mandatory — cannot be dismissed empty)")
        form = QFormLayout()
        cb_reason = QComboBox(); cb_reason.addItems(REASON_OPTIONS)
        ed_desc = QLineEdit(); ed_desc.setPlaceholderText("Minimum 10 characters")
        cb_sev = QComboBox(); cb_sev.addItems(SEVERITY_OPTIONS)
        cb_again = QComboBox(); cb_again.addItems(RUN_AGAIN_OPTIONS)
        form.addRow("Reason:", cb_reason)
        form.addRow("Description:", ed_desc)
        form.addRow("Severity:", cb_sev)
        form.addRow("Would you run this test again on this motor:", cb_again)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        v = QVBoxLayout(dlg); v.addLayout(form); v.addWidget(bb)
        warn = QLabel(""); v.addWidget(warn)

        def _try_ok():
            note = AbortNote(
                reason=cb_reason.currentText(),
                description=ed_desc.text().strip(),
                severity=cb_sev.currentText(),
                would_run_again=cb_again.currentText(),
            )
            ok, why = note.validate()
            if not ok:
                warn.setText(f"⚠  {why}")
                return
            self._persist_partial_test(trigger_type, trigger_line, note)
            dlg.accept()
        bb.accepted.connect(_try_ok)
        dlg.exec()

    def _persist_partial_test(self, trigger_type: str, trigger_line: str,
                                note) -> None:
        from ..partial_test import make_partial_test
        try:
            counts = {
                "coldstart": len(self._coldstart_rows),
                "noload":    len(self._noload_rows),
                "operational": len(self._op_rows),
                "cycling":   len(self._cyc_rows),
                "pump":      len(self._pump_rows),
            }
            elapsed = float(getattr(self.stopwatch, "elapsed", lambda: 0.0)())
            pt = make_partial_test(
                motor_id=str(getattr(self.mf, "motor_id", "")),
                test_kind=str(getattr(self.engine.step, "name", "unknown")),
                trigger=trigger_type,
                duration_completed_s=elapsed,
                operator_note=note,
                finding_note=f"{trigger_line}  captured_rows={counts}",
            )
            self.mf.write_json("partial_test.json", pt.as_dict(),
                                 allow_overwrite=False)
            # Append to summary.json aborted_tests[]
            summary_path = self.mf.base / "summary.json"
            summary = {}
            if summary_path.exists():
                import json
                try: summary = json.loads(summary_path.read_text())
                except Exception: summary = {}
            summary.setdefault("aborted_tests", []).append(pt.as_dict())
            self.mf.write_json("summary.json", summary, allow_overwrite=True)
            self.mf.log(f"partial_test.json written — reason={note.reason} "
                          f"severity={note.severity}")
        except Exception as e:
            self.mf.log(f"partial_test.json write FAILED: {e}")

    # ---- state / clock
    def _tick(self):
        from time import monotonic
        self._clock.setText(datetime.now(KKTC_TZ).strftime("%H:%M:%S KKTC"))
        # operational auto-stop + live remaining-time indicator
        if self.engine.step == Step.HOT_OPERATIONAL and self.engine.energised:   # D-137
            el = self.engine.operational_elapsed_s()
            remaining = max(0.0, OPERATIONAL_RUN_DEFAULT_S - el)
            # Refresh the order label once per second so the operator sees
            # exactly how much longer the motor will run.
            if int(el) != getattr(self, "_last_op_shown_s", -1):
                self._last_op_shown_s = int(el)
                self.order.energise(
                    f"ENERGISED — {int(el)} s of {int(OPERATIONAL_RUN_DEFAULT_S)} s  "
                    f"({int(remaining)} s remaining).  Auto-stops at time-up.")
            if el >= OPERATIONAL_RUN_DEFAULT_S:
                self._stop_operational()
        # pump-phase auto-advance
        if self.engine.step == Step.HOT_PUMP and self._pump_phase:
            elapsed = monotonic() - self._pump_phase_started
            if self._pump_phase == "closed" and elapsed >= SUB_B_CLOSED_WINDOW_S:
                self._pump_next_phase()
            elif self._pump_phase == "open" and elapsed >= SUB_B_OPEN_WINDOW_S:
                self._pump_next_phase()
        # cycling phase auto-advance (D-14)
        if self.engine.step == Step.HOT_CYCLING and self._cyc_state:
            elapsed = monotonic() - self._cyc_state.phase_started_at
            if self._cyc_state.phase == "on"  and elapsed >= CYCLING_ON_S:
                self._cycling_finish_on_phase()
            elif self._cyc_state.phase == "off" and elapsed >= CYCLING_OFF_S:
                self._cycling_finish_off_phase()
        # Installation (Sub-D) phase auto-advance — 30 s per phase
        if self.engine.step == Step.HOT_INSTALLATION and self._inst_phase:
            elapsed = monotonic() - self._inst_phase_started
            from ..config import INSTALL_MEASURE_S, INSTALL_SETTLE_S
            if elapsed >= INSTALL_SETTLE_S + INSTALL_MEASURE_S:
                if self._inst_phase == "anchored":
                    self._installation_finish_anchored_phase()
                elif self._inst_phase == "unanchored":
                    self._installation_finish_unanchored_phase()
        # PI countdown — live per-tick, with a big remaining-time readout so
        # the operator can see it going instead of waiting for a milestone flip.
        if self.engine.step == Step.COLD_PI and self._pi_started_at:
            el = monotonic() - self._pi_started_at
            if self._pi_r1 is None:
                remaining = PI_ABSORPTION_S - el
                if remaining > 0:
                    self.order.info(
                        f"⏱  R@1 min in {int(remaining)} s.\n"
                        "You can type the meter reading any time — click "
                        "'Enter R@1 min'.")
                else:
                    self.order.warn(
                        f"⏱  {int(el)} s elapsed (past 1 min) — READ METER NOW "
                        "and click 'Enter R@1 min'.")
            elif self._pi_r3 is None:
                remaining = IR_SECOND_READING_S - el
                if remaining > 60:
                    self.order.info(
                        f"⏱  R@3 min in {int(remaining)} s "
                        f"({remaining/60:.1f} min remaining).\n"
                        "Keep the meter TEST button held. You can enter the "
                        "reading any time.")
                elif remaining > 0:
                    self.order.info(
                        f"⏱  R@3 min in {int(remaining)} s. Meter ready?")
                else:
                    self.order.warn(
                        f"⏱  {int(el)} s elapsed (past 3 min) — READ METER NOW "
                        "and click 'Enter R@3 min'.")
        if self.engine.ctx.tpqi:
            self.gauge.set_value(self.engine.ctx.tpqi.tpqi, self.engine.ctx.tpqi.band)
            self.tpqi_note.setText(
                f"S_Ra={self.engine.ctx.tpqi.s_ra} · "
                f"S_Ic={self.engine.ctx.tpqi.s_ic} · "
                f"S_PF={self.engine.ctx.tpqi.s_pf}"
                + (" · VETO" if self.engine.ctx.tpqi.veto_triggered else ""))

    def _on_state_change(self, s: Step):
        self._render_step()

    def _on_alert(self, msg: str):
        self.order.warn(msg)

    def _render_step(self):
        s = self.engine.step
        if s == Step.COLD_RESISTANCE:
            self.order.info("COLD BLOCK — measure winding resistance with your multimeter.")
            self.btn_primary.setText("Enter R_meas")
            self.btn_secondary.setText("Manual entry"); self.btn_secondary.setEnabled(True)
        elif s == Step.COLD_PF:
            self.order.info("COLD BLOCK — cold-start power factor.")
            self.btn_primary.setText("Start cold-start PF")
            self.btn_secondary.setEnabled(False)
        elif s == Step.COLD_PI:
            # Show recommendation using S_Ra alone (I_NL not known yet).
            s_ra = self._s_ra_so_far()
            band = "?" if s_ra is None else ("HIGH" if s_ra >= 71 else ("LOW" if s_ra < 40 else "MED"))
            recommend, why = recommend_pi(band, s_ra)
            self.row_PI.set_state("active", "recommended" if recommend else "optional")
            colour_hint = "  ★ recommended" if recommend else ""
            self.order.info(
                f"COLD_PI — Polarisation Index (Meco-G, {PI_TEST_VOLTAGE_V} V DC).{colour_hint}\n"
                f"{why}")
            self.btn_primary.setText("Run PI test")
            self.btn_secondary.setText("Skip PI"); self.btn_secondary.setEnabled(True)
        elif s == Step.HOT_NOLOAD:
            self.order.info("HOT BLOCK — no-load run.")
            self.btn_primary.setText("Start no-load")
            self.btn_secondary.setText("Stop"); self.btn_secondary.setEnabled(True)
        elif s == Step.HOT_OPERATIONAL:
            self.order.info("HOT BLOCK — operational run.")
            self.btn_primary.setText("Start operational")
            self.btn_secondary.setText("Stop"); self.btn_secondary.setEnabled(True)
        elif s == Step.HOT_CYCLING:
            self.order.info(
                f"HOT BLOCK — cycling test ({CYCLING_N_CYCLES}× on/off).\n"
                "Catches starting-capacitor drift, shorted turns, bearing wear "
                "that steady runs miss.")
            self.row_CY.set_state("active", "optional")
            self.btn_primary.setText("Start cycling")
            self.btn_secondary.setText("Skip"); self.btn_secondary.setEnabled(True)
        elif s == Step.HOT_INSTALLATION:
            self.order.info(
                "HOT BLOCK — installation test (Sub-Study D).\n"
                "Compares vibration + sound with bolts TIGHT vs FINGER-TIGHT.\n"
                "Detects motors that will run rough in a bad household install.")
            self.row_IN.set_state("active", "optional · ~2 min")
            self.btn_primary.setText("Start installation test")
            self.btn_secondary.setText("Skip"); self.btn_secondary.setEnabled(True)
        elif s == Step.HOT_PUMP:
            band = self.engine.ctx.tpqi.band if self.engine.ctx.tpqi else "?"
            offer, style, why = recommend_sub_b(band, getattr(self, "_coupled", False))
            hint = "  ★ recommended" if style == "green" else ""
            self.order.info(
                f"HOT BLOCK — pump run (2-state: closed then open).{hint}\n{why}")
            self.btn_primary.setText("Start pump — CLOSED phase")
            self.btn_secondary.setText("Skip pump"); self.btn_secondary.setEnabled(True)
        elif s == Step.HOT_SUB_B_EFFICIENCY:
            if self.engine.ctx.sub_b_result:
                r = self.engine.ctx.sub_b_result
                self.order.info(
                    f"Sub-B result — η ≈ {r.eff_combined:.1f} %  "
                    f"(P_hyd {r.p_hyd_w:.0f} W / P_in {r.p_in_open_w:.0f} W)")
            else:
                self.order.info("Sub-B skipped.")
            self.btn_primary.setText("Continue → Done")
            self.btn_secondary.setText("Skip"); self.btn_secondary.setEnabled(False)
        elif s == Step.DONE:
            self.order.info("All required tests complete. Save and finish.")
            self.btn_primary.setText("Finish")
            self.btn_secondary.setEnabled(False)


# ─────────────────────────────────────────────────────────────────────────────
# Small helpers
# ─────────────────────────────────────────────────────────────────────────────
def _section_header(title: str) -> QLabel:
    lbl = QLabel(title)
    lbl.setStyleSheet("color:#888; font-size:11px; font-weight:700; letter-spacing:1px;"
                       " padding:8px 0 2px 0;")
    return lbl


def _v_note(v: float) -> str:
    if v < 200: return "low mains"
    if v > 250: return "high mains"
    return "OK"

def _kw(p) -> str:
    return "kW unknown" if p is None else f"{p:.2f} kW"


def _i_note(i: float, i_rated: float) -> str:
    if i_rated <= 0: return ""
    r = i / i_rated
    if r < 0.1: return "no motor / off"
    if r > 1.15: return "over-current"
    if r > 0.9:  return "near rated"
    return ""

def _i_colour(i: float, i_rated: float) -> str:
    if i_rated <= 0: return "#eee"
    r = i / i_rated
    if r > 1.15: return "#d9534f"
    if r > 0.9:  return "#f0ad4e"
    return "#eee"

def _pf_note(pf: float) -> str:
    if pf < 0.30: return "very low PF"
    if pf < 0.55: return "low — check windings"
    return "healthy"


def _t_note(t: float) -> str:
    if t > 120: return "HOT — over limit"
    if t > 80:  return "rising"
    return ""


# button styles
_BTN_PRIMARY = (
    "QPushButton { background:#5cb85c; color:#111; font-size:18px; font-weight:700;"
    "  border:none; border-radius:8px; padding:12px 24px; min-width:180px;}"
    "QPushButton:disabled { background:#333; color:#666;}"
)
_BTN_MUTED = (
    "QPushButton { background:#333; color:#eee; font-size:16px;"
    "  border:1px solid #555; border-radius:8px; padding:10px 20px; min-width:120px;}"
    "QPushButton:disabled { background:#1a1a1a; color:#555; border-color:#333;}"
)
_BTN_WARN = (
    "QPushButton { background:#f0ad4e; color:#111; font-size:16px; font-weight:700;"
    "  border:none; border-radius:8px; padding:12px;}"
)
_BTN_DANGER = (
    "QPushButton { background:#d9534f; color:#fff; font-size:18px; font-weight:800;"
    "  border:none; border-radius:8px; padding:14px;}"
    "QPushButton:hover { background:#c9302c;}"
)
