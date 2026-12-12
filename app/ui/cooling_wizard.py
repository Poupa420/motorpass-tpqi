"""PART G (D-81) — operator-facing cooling-protocol wizard.

Sequences the Sub-Study D captures:
  1. 0 % obstruction (baseline)   — cooling run (target 8 min, IEC gate live)
  2. 50 % obstruction              — cooling run
  3. 100 % obstruction             — cooling run
  4. Bolted mounting               — 60 s vibration capture
  5. Unbolted mounting             — 60 s vibration capture
  6. Result                        — verdicts + write sub_study_d.json

Live IEC-60034-1 abort gate: when the housing rise above ambient reaches
the class limit the run ends, the wizard switches the motor OFF and the run
is recorded as `aborted_at_iec_limit`.

D-152 (P11): the wizard owns the SSR for exactly its own captures (M1 at
Start/Capture, M0 in `finally` and when the dialog closes). Samples come
from a caller-provided source: live runs tail the daily raw CSVs the
RawLogger writes (D-149, non-blocking), tests pass a synthetic generator.

Only depends on app.sub_study_d, app.vibration_metrics, and PyQt6.
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator, Optional

import numpy as np
from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..config import KKTC_TZ, PZEM_FRESH_AGE_MS
from ..corrections import CtCalibration, correct_current, correct_power
from ..sub_study_d import (
    IEC_60034_1_RISE_LIMITS_K,
    MAX_RUN_S_HARD_CAP,
    analyse_cooling_run,
    analyse_mounting_comparison,
    build_sub_study_d,
)
from ..vibration_metrics import compute_metrics


# ─────────────────────────────────────────────────────────────────────────────
# Sample source protocol — dependency injection
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class SlowFrame:
    """Minimal slow-sample view the wizard consumes."""
    t_s: float
    T_fan: float
    T_shaft: float
    T_cable: float
    T_amb: float
    V: float
    I: float
    P: float


@dataclass
class VibFrame:
    """Minimal vibration-sample view — magnitude in g."""
    t_s: float
    a_g: float


SlowSource = Callable[[int, float], Iterator[SlowFrame]]
VibSource  = Callable[[int], Iterator[VibFrame]]


# ─────────────────────────────────────────────────────────────────────────────
# Wizard
# ─────────────────────────────────────────────────────────────────────────────
COOLING_STEPS = [
    ("unobstructed", "0 % (baseline — no cover)"),
    ("50pct",        "50 % obstruction (partial cover on fan cowl)"),
    ("100pct",       "100 % obstruction (full cover)"),
]
MOUNTING_STEPS = [
    ("bolted",   "Bolts tightened to spec"),
    ("unbolted", "Bolts loosened to finger-tight (per D-13)"),
]

DEFAULT_COOLING_MAX_S = 8 * 60      # 8 min cap per level
DEFAULT_VIB_CAPTURE_S = 60


class CoolingWizard(QDialog):
    """Modal wizard for Sub-Study D.

    Parameters
    ----------
    motor_dir      : Path to the motor folder (sub_study_d.json is written here)
    motor_id       : Human-readable motor identifier
    m_motor_kg     : Motor mass (kg) from motor_class_lookups, or None when
                     unknown (D-151: P_in_thermal is then refused, not guessed)
    p_in_w         : Fallback electrical P_in (W), used only when the source
                     carries no measured P (synthetic / replay). Live runs use
                     the median calibrated PZEM P of each run (D-151).
    energise /
    de_energise    : D-152 (P11) relay callables. The wizard switches the SSR
                     ON at Start/Capture and OFF when the run ends for any
                     reason (limit, timeout, Stop, error, dialog closed).
    slow_source    : Callable(duration_s, iec_abort_rise_k) -> Iterator[SlowFrame]
                     Real ops wire this to the live SlowSample stream.
    vib_source     : Callable(duration_s) -> Iterator[VibFrame]
                     Real ops wire this to the live vibration stream.
    iec_class      : "B" | "F" | "H" — default "F"
    """

    def __init__(self, motor_dir: Path, motor_id: str,
                  m_motor_kg: Optional[float], p_in_w: Optional[float],
                  slow_source: SlowSource, vib_source: VibSource,
                  iec_class: str = "F", parent=None,
                  energise: Optional[Callable[[], object]] = None,
                  de_energise: Optional[Callable[[], object]] = None,
                  ambient_c: Optional[float] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sub-Study D — cooling + mounting wizard")
        self.setModal(True)
        self.resize(760, 620)

        self._motor_dir = Path(motor_dir)
        self._motor_id = motor_id
        self._m_motor_kg = None if m_motor_kg is None else float(m_motor_kg)
        self._p_in_w = None if p_in_w is None else float(p_in_w)
        self._energise, self._de_energise = energise, de_energise
        self._energised_here = False
        self._ambient_c = ambient_c           # D-155: today's MAX6675 day-start ambient
        self._p_in_runs: list[float] = []      # measured P_in per cooling run
        self._slow = slow_source
        self._vib  = vib_source
        self._iec_class = iec_class
        self._iec_rise_limit_k = IEC_60034_1_RISE_LIMITS_K[iec_class]

        # State
        self._cooling_runs: list = []         # analyse_cooling_run results
        self._mounting_rms: dict[str, float] = {}
        self._cool_lbls: dict[str, dict[str, QLabel]] = {}
        self._cool_bars: dict[str, QProgressBar] = {}
        self._cool_ctrls: dict[str, tuple[QPushButton, QPushButton]] = {}
        self._mnt_ctrls: dict[str, QPushButton] = {}
        self._abort_flag: bool = False
        self.result_path: Optional[Path] = None

        # Build UI
        outer = QVBoxLayout(self)
        head = QLabel(
            f"<b>Motor:</b> {motor_id} &nbsp; · &nbsp;"
            f"<b>Class:</b> {iec_class} (rise limit "
            f"{self._iec_rise_limit_k} K) &nbsp; · &nbsp;"
            f"<b>Mass:</b> {'unknown' if m_motor_kg is None else f'{m_motor_kg:.1f} kg'} &nbsp; · &nbsp;"
            f"<b>P_in:</b> measured per run (PZEM, calibrated)")
        outer.addWidget(head)

        # Step list on the left, active step on the right
        row = QHBoxLayout()
        self._list = QListWidget()
        self._list.setMaximumWidth(280)
        for _key, label in COOLING_STEPS:
            self._list.addItem(QListWidgetItem("⏳  Cooling: " + label))
        for _key, label in MOUNTING_STEPS:
            self._list.addItem(QListWidgetItem("⏳  Mounting: " + label))
        self._list.addItem(QListWidgetItem("⏳  Result"))
        row.addWidget(self._list)

        self._stack = QStackedWidget()
        for i, (key, label) in enumerate(COOLING_STEPS):
            self._stack.addWidget(self._build_cooling_page(i, key, label))
        for i, (key, label) in enumerate(MOUNTING_STEPS):
            self._stack.addWidget(self._build_mounting_page(len(COOLING_STEPS) + i, key, label))
        self._stack.addWidget(self._build_result_page())
        row.addWidget(self._stack, 1)
        outer.addLayout(row, 1)

        self._button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self._button_box.rejected.connect(self.reject)
        outer.addWidget(self._button_box)

        self._go(0)

    # ── Cooling page ──────────────────────────────────────────────────────
    def _build_cooling_page(self, idx: int, key: str, label: str) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel(f"<h3>Cooling step {idx + 1} of {len(COOLING_STEPS)}</h3>"))
        v.addWidget(QLabel(
            f"<b>Obstruction:</b> {label}<br>"
            "1. Attach the specified cover to the fan cowl.<br>"
            "2. Verify motor mounting is bolted.<br>"
            "3. Confirm ambient temperature has stabilised.<br>"
            "4. Click <b>Start</b> — the wizard switches the motor ON (no-load) and "
            "switches it OFF at the IEC "
            f"{self._iec_class}-class rise limit ({self._iec_rise_limit_k} K), "
            f"after {DEFAULT_COOLING_MAX_S//60} min, on Stop, or if you close the wizard.<br>"
            "Change the cover only while the motor is OFF."))

        gb = QGroupBox("Live readout")
        f = QFormLayout(gb)
        self._cool_lbls[key] = {
            "T_shaft":   QLabel("—"),
            "T_ambient": QLabel("—"),
            "rise_k":    QLabel("—"),
            "elapsed":   QLabel("—"),
        }
        f.addRow("T_shaft (°C)",   self._cool_lbls[key]["T_shaft"])
        f.addRow("T_ambient (°C)", self._cool_lbls[key]["T_ambient"])
        f.addRow("Rise (K)",       self._cool_lbls[key]["rise_k"])
        f.addRow("Elapsed (s)",    self._cool_lbls[key]["elapsed"])
        pb = QProgressBar()
        pb.setRange(0, DEFAULT_COOLING_MAX_S)
        f.addRow("Progress", pb)
        self._cool_bars[key] = pb
        v.addWidget(gb)

        # Controls
        h = QHBoxLayout()
        start = QPushButton(f"Start run — obstruction {label}")
        stop  = QPushButton("Stop (abort)")
        stop.setEnabled(False)
        h.addWidget(start); h.addWidget(stop); h.addStretch(1)
        v.addLayout(h)
        v.addStretch(1)

        self._cool_ctrls[key] = (start, stop)
        start.clicked.connect(lambda _c=False, k=key, i=idx: self._run_cooling(k, i))
        stop.clicked.connect(lambda _c=False, k=key: self._abort_cooling(k))
        return w

    # ── Mounting page ─────────────────────────────────────────────────────
    def _build_mounting_page(self, idx: int, key: str, label: str) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel(f"<h3>Mounting step {idx - len(COOLING_STEPS) + 1} of {len(MOUNTING_STEPS)}</h3>"))
        v.addWidget(QLabel(
            f"<b>Mounting state:</b> {label}<br>"
            "1. Physically set the mounting bolts to the specified state.<br>"
            f"2. Click Capture — the wizard switches the motor ON (no-load), records "
            f"{DEFAULT_VIB_CAPTURE_S} s of vibration, then switches it OFF."))

        h = QHBoxLayout()
        start = QPushButton(f"Capture {DEFAULT_VIB_CAPTURE_S}s vibration ({label.split()[0]})")
        h.addWidget(start); h.addStretch(1)
        v.addLayout(h)
        self._mnt_ctrls[key] = start
        start.clicked.connect(lambda _c=False, k=key: self._run_mounting(k))
        v.addStretch(1)
        return w

    # ── Result page ────────────────────────────────────────────────────────
    def _build_result_page(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self._result_label = QLabel(
            "Complete every cooling + mounting capture; the verdict appears here.")
        self._result_label.setWordWrap(True)
        v.addWidget(self._result_label, 1)
        self._finalise_btn = QPushButton("Compute verdict + save sub_study_d.json")
        self._finalise_btn.setEnabled(False)
        self._finalise_btn.clicked.connect(self._finalise)
        v.addWidget(self._finalise_btn)
        return w

    # ── Navigation ─────────────────────────────────────────────────────────
    def _go(self, index: int) -> None:
        self._stack.setCurrentIndex(index)
        self._list.setCurrentRow(index)

    def _mark_step_done(self, index: int) -> None:
        item = self._list.item(index)
        if item is None:
            return
        text = item.text().replace("⏳", "✅")
        item.setText(text)

    # ── D-152 (P11): the wizard owns the SSR for exactly its own runs ──────
    def _motor_on(self) -> bool:
        if self._energise is None:            # synthetic / replay source
            return True
        if self._energise() is False:
            QMessageBox.warning(self, "Motor not switched on",
                                "M1 was not delivered (serial port not open). Run not started.")
            return False
        self._energised_here = True
        return True

    def _motor_off(self) -> None:
        if self._energised_here and self._de_energise is not None:
            self._de_energise()
        self._energised_here = False

    def done(self, r: int) -> None:
        self._abort_flag = True               # a run in progress stops at its next sample
        self._motor_off()
        super().done(r)

    # ── Cooling execution ──────────────────────────────────────────────────
    def _run_cooling(self, key: str, idx: int) -> None:
        start_btn, stop_btn = self._cool_ctrls[key]
        start_btn.setEnabled(False); stop_btn.setEnabled(True)
        t0 = None
        t_amb0 = None
        t_series: list[float] = []
        T_probe: list[float] = []
        T_fan_end: Optional[float] = None
        T_shaft_end: Optional[float] = None
        T_cable_end: Optional[float] = None
        self._abort_flag = False

        pb = self._cool_bars[key]
        lbls = self._cool_lbls[key]

        p_meas: list[float] = []
        if not self._motor_on():
            start_btn.setEnabled(True); stop_btn.setEnabled(False)
            return
        try:
            for frame in self._slow(DEFAULT_COOLING_MAX_S, float(self._iec_rise_limit_k)):
                if self._abort_flag:
                    break   # abort recorded on the CoolingRun via analyse_cooling_run
                if not math.isfinite(frame.t_s):
                    continue
                if t0 is None:
                    t0 = frame.t_s
                # D-151: ambient = first real TAMB reading; NaN is never replaced by a guess
                if t_amb0 is None and math.isfinite(frame.T_amb):
                    t_amb0 = frame.T_amb
                elif t_amb0 is None and self._ambient_c is not None:
                    t_amb0 = self._ambient_c      # D-155: no TAMB sensor → day-start ambient
                if math.isfinite(frame.P):
                    p_meas.append(frame.P)
                t_rel = frame.t_s - t0
                t_series.append(t_rel)
                T_probe.append(frame.T_shaft)     # Use shaft as the primary probe
                T_fan_end   = frame.T_fan
                T_shaft_end = frame.T_shaft
                T_cable_end = frame.T_cable
                rise = frame.T_shaft - t_amb0 if t_amb0 is not None else float("nan")
                lbls["T_shaft"].setText(f"{frame.T_shaft:.1f}")
                lbls["T_ambient"].setText(f"{t_amb0:.1f}" if t_amb0 is not None
                                          else "no reading (DHT22 NaN)")
                lbls["rise_k"].setText(f"{rise:.1f}" if math.isfinite(rise) else "—")
                lbls["elapsed"].setText(f"{int(t_rel)}")
                pb.setValue(int(t_rel))
                if rise >= self._iec_rise_limit_k or t_rel >= MAX_RUN_S_HARD_CAP:
                    break   # abort recorded on the CoolingRun via analyse_cooling_run
        finally:
            self._motor_off()

        stop_btn.setEnabled(False)
        if len(t_series) < 3:
            QMessageBox.warning(self, "Insufficient samples",
                                 f"Only {len(t_series)} samples captured — "
                                 "cannot fit thermal exponential.")
            start_btn.setEnabled(True)
            return
        if t_amb0 is None:
            QMessageBox.warning(self, "No ambient reading",
                "No ambient: no TAMB sensor and no day-start ambient "
                "(raw/YYYYMMDD_ambient.json), so the rise above ambient cannot be computed. Run not stored (the raw rows stay in the daily "
                "black-box CSV). Fix the DHT22 and repeat this step.")
            start_btn.setEnabled(True)
            return

        p_in = float(np.median(p_meas)) if p_meas else self._p_in_w
        run = analyse_cooling_run(
            obstruction_level=key,
            t_s=np.asarray(t_series, dtype=float),
            T_probe_c=np.asarray(T_probe, dtype=float),
            t_ambient_c=float(t_amb0),
            m_motor_kg=self._m_motor_kg,
            p_in_electrical_w=p_in,
            iec_class=self._iec_class,
            T_fan_end=T_fan_end, T_shaft_end=T_shaft_end,
            T_cable_end=T_cable_end,
        )
        if p_in is not None:
            self._p_in_runs.append(p_in)
        self._cooling_runs.append(run)
        self._mark_step_done(idx)
        # Advance to next step (200ms defer). No modal popup — status is
        # visible via the step-list checkmarks + the result page. Modal
        # popups would deadlock the headless test path.
        QTimer.singleShot(200, lambda: self._go(idx + 1))
        self._maybe_enable_finalise()

    def _abort_cooling(self, key: str) -> None:
        self._abort_flag = True

    # ── Mounting execution ─────────────────────────────────────────────────
    def _run_mounting(self, key: str) -> None:
        idx = len(COOLING_STEPS) + list(dict(MOUNTING_STEPS).keys()).index(key)
        btn = self._mnt_ctrls[key]
        btn.setEnabled(False)
        samples: list[float] = []
        t_samples: list[float] = []
        self._abort_flag = False
        if not self._motor_on():
            btn.setEnabled(True)
            return
        try:
            for frame in self._vib(DEFAULT_VIB_CAPTURE_S):
                if self._abort_flag:
                    break
                if math.isfinite(frame.t_s) and math.isfinite(frame.a_g):
                    t_samples.append(frame.t_s); samples.append(frame.a_g)
        finally:
            self._motor_off()
        if len(samples) < 32:
            QMessageBox.warning(self, "Insufficient samples",
                                 f"Only {len(samples)} vibration samples — "
                                 "cannot compute band RMS.")
            btn.setEnabled(True)
            return
        arr = np.asarray(samples, dtype=float)
        t_arr = np.asarray(t_samples, dtype=float)
        dur = float(t_arr[-1] - t_arr[0])
        if dur <= 0:
            QMessageBox.warning(self, "No timing", "Vibration samples carry no usable time base.")
            btn.setEnabled(True)
            return
        # D-149: mean rate over the capture. PC-side timestamps arrive in USB
        # batches, so a median Δt (what compute_metrics does with t_s) can be
        # 0–2 ms and give a 10× wrong fs; the mean over 60 s is robust.
        fs = (len(samples) - 1) / dur
        # D-102: mounting ratio uses the 0.5-5 Hz band RMS which is a
        # spectral / band-limited claim. It is only defensible when the
        # DLPF-44Hz continuous-stream firmware setting is confirmed
        # active. The wizard's default is dlpf_applied=True — the wizard
        # is expected to run only on post-D-100 firmware. Operator can
        # override via the smoke test.
        metrics = compute_metrics(arr, fs_nominal_hz=fs, t_s=None,
                                     dlpf_applied=True)
        band_low = metrics.band_rms_low_g
        if band_low is None:
            QMessageBox.warning(self, "Alias-contaminated capture",
                                 "Vibration capture was flagged alias-"
                                 "contaminated (dlpf_applied=False). "
                                 "Mounting ratio needs the 0.5-5 Hz band RMS. "
                                 "Re-flash D-100 firmware and re-run.")
            btn.setEnabled(True)
            return
        self._mounting_rms[key] = band_low
        self._mark_step_done(idx)
        QTimer.singleShot(200, lambda: self._go(idx + 1))
        self._maybe_enable_finalise()

    # ── Finalise ───────────────────────────────────────────────────────────
    def _maybe_enable_finalise(self) -> None:
        if (len(self._cooling_runs) >= len(COOLING_STEPS)
                and set(self._mounting_rms.keys()) >= {"bolted", "unbolted"}):
            self._finalise_btn.setEnabled(True)

    def _finalise(self) -> None:
        result = build_sub_study_d(
            motor_id=self._motor_id,
            m_motor_kg=self._m_motor_kg,
            p_in_electrical_w=(float(np.median(self._p_in_runs)) if self._p_in_runs else None),
            cooling_runs=self._cooling_runs,
            bolted_band_rms_low_g=self._mounting_rms.get("bolted"),
            unbolted_band_rms_low_g=self._mounting_rms.get("unbolted"),
        )
        self.result_path = self._motor_dir / "sub_study_d.json"
        self.result_path.write_text(json.dumps(result.__dict__, indent=2))
        _ratio, verdict_m = analyse_mounting_comparison(
            self._mounting_rms.get("bolted"),
            self._mounting_rms.get("unbolted"),
        )
        self._result_label.setText(
            f"<b>Written:</b> {self.result_path}<br><br>"
            f"<b>Three-point CV:</b> {result.p_thermal_cv_pct} %<br>"
            f"{result.p_thermal_agreement_verdict}<br><br>"
            f"<b>Mounting ratio:</b> {result.mounting_ratio}<br>{verdict_m}<br><br>"
            f"<i>Dated:</i> {datetime.now(KKTC_TZ).isoformat(timespec='seconds')}")
        self._mark_step_done(self._stack.count() - 1)
        self._finalise_btn.setEnabled(False)
        # Swap Close → OK
        self._button_box.setStandardButtons(QDialogButtonBox.StandardButton.Ok)
        self._button_box.accepted.connect(self.accept)


# ─────────────────────────────────────────────────────────────────────────────
# Sample sources
# ─────────────────────────────────────────────────────────────────────────────
def _qt_wait(seconds: float) -> None:
    """D-149: wait with the Qt event loop running. The GUI thread is the one
    draining serial into the daily CSV these sources tail; time.sleep() here
    froze the GUI, so the file never grew and the wizards captured nothing."""
    loop = QEventLoop()
    QTimer.singleShot(max(1, int(seconds * 1000)), loop.quit)
    loop.exec()


def tail_daily_csv(csv_path: Path, duration_s: float, poll_s: float = 0.5,
                   wait: Callable[[float], None] = _qt_wait) -> Iterator[dict[str, str]]:
    """D-149: yield the rows (header → text) appended to `csv_path` AFTER this
    call — never the day's earlier rows — and only complete lines, so a row
    being written is not parsed half-finished. Stops after duration_s."""
    header: Optional[list[str]] = None
    pos = csv_path.stat().st_size if csv_path.exists() else 0
    t_end = time.monotonic() + duration_s
    while time.monotonic() < t_end:
        if csv_path.exists():
            with csv_path.open("rb") as f:
                if header is None:
                    first = f.readline()
                    if first.endswith(b"\n"):
                        header = first.decode("utf-8", "replace").strip().split(",")
                        pos = max(pos, len(first))
                f.seek(pos)
                data = f.read() if header is not None else b""
            cut = data.rfind(b"\n") + 1
            if cut and header is not None:
                pos += cut
                for line in data[:cut].decode("utf-8", "replace").splitlines():
                    cols = line.split(",")
                    if len(cols) == len(header):
                        yield dict(zip(header, cols))
        wait(poll_s)


def _fnum(row: dict[str, str], key: str) -> float:
    try:
        return float(row.get(key, "nan"))
    except ValueError:
        return float("nan")


def corrected_ip(row: dict[str, str], cal: Optional[CtCalibration]) -> tuple[float, float]:
    """D-150: calibrated (I, P) from a daily raw row, through the one owner of
    the CT correction (app.corrections). NaN when there is no usable
    calibration or the register is stale (D-112 age outside 0–PZEM_FRESH_AGE_MS)."""
    if cal is None or cal.refusal_reason() is not None:
        return float("nan"), float("nan")
    def fresh(k: str) -> bool:
        a = _fnum(row, k)
        return math.isfinite(a) and 0 <= a <= PZEM_FRESH_AGE_MS
    i_raw, p_raw = _fnum(row, "I_pzem"), _fnum(row, "P")
    i = correct_current(i_raw, cal) if fresh("I_age_ms") and math.isfinite(i_raw) else float("nan")
    p = correct_power(p_raw, cal) if fresh("P_age_ms") and math.isfinite(p_raw) else float("nan")
    return i, p


def live_slow_source_from_daily_csv(csv_path: Path, cal: Optional[CtCalibration] = None,
                                    poll_s: float = 0.5):
    """Tail the daily slow-stream raw CSV (RawLogger layout). D-149: time is
    the PC-monotonic `millis` column (there is no t_s column in that file);
    TAMB is passed through raw (NaN = no DHT22 reading) — the wizard owns the
    ambient and the rise-limit decision."""
    def _iter(duration_s: int, iec_rise_limit_k: float) -> Iterator[SlowFrame]:
        for row in tail_daily_csv(csv_path, duration_s, poll_s):
            i, p = corrected_ip(row, cal)
            yield SlowFrame(t_s=_fnum(row, "millis") / 1000.0, T_fan=_fnum(row, "T_fan"),
                            T_shaft=_fnum(row, "T_shaft"), T_cable=_fnum(row, "T_cable"),
                            T_amb=_fnum(row, "TAMB"), V=_fnum(row, "V"), I=i, P=p)
    return _iter


def live_vib_source_from_daily_csv(csv_path: Path, poll_s: float = 0.5):
    """Tail the daily vibration raw CSV. Yields |a| in g; time from `millis`."""
    def _iter(duration_s: int) -> Iterator[VibFrame]:
        for row in tail_daily_csv(csv_path, duration_s, poll_s):
            ax, ay, az = _fnum(row, "ax2"), _fnum(row, "ay2"), _fnum(row, "az2")
            yield VibFrame(t_s=_fnum(row, "millis") / 1000.0,
                           a_g=float(np.sqrt(ax * ax + ay * ay + az * az)))
    return _iter


def csv_slow_source(csv_path: Path):
    """D-100 (Item 2): replay a completed test's raw CSV (per-motor
    `t_s,V,I,P,PF,T_fan,T_shaft,T_cable[,state]` or the daily raw layout).
    D-151: a file without TAMB gives T_amb = NaN (R3) — never 25 °C. I/P are
    passed as stored; the cooling analysis does not use them."""
    import csv as _csv
    from datetime import datetime as _dt

    def _iter(duration_s: int, iec_rise_limit_k: float) -> Iterator[SlowFrame]:
        with csv_path.open("r") as f:
            rdr = _csv.reader(f)
            hdr = next(rdr, None)
            if hdr is None:
                return
            def col(name: str) -> int:
                try: return hdr.index(name)
                except ValueError: return -1
            ci_t = col("t_s") if col("t_s") >= 0 else col("kktc_time")
            ci = {k: col(k) for k in ("V", "P", "T_fan", "T_shaft", "T_cable", "TAMB")}
            ci["I"] = col("I") if col("I") >= 0 else col("I_pzem")
            t0: float | None = None
            for row in rdr:
                if not 0 <= ci_t < len(row):
                    continue
                try:
                    try:
                        t_s = float(row[ci_t])
                    except ValueError:
                        t_s = _dt.fromisoformat(row[ci_t]).timestamp()
                    v = {k: float(row[i]) if 0 <= i < len(row) and row[i] != "" else float("nan")
                         for k, i in ci.items()}
                except ValueError:
                    continue
                if t0 is None:
                    t0 = t_s
                t_rel = t_s - t0
                yield SlowFrame(t_s=t_rel, T_fan=v["T_fan"], T_shaft=v["T_shaft"],
                                T_cable=v["T_cable"], T_amb=v["TAMB"],
                                V=v["V"], I=v["I"], P=v["P"])
                if t_rel > duration_s:
                    return
    return _iter


def synthetic_slow_source(m: float = 15.0, c: float = 500.0,
                            P: float = 200.0, hA: float = 4.0,
                            T_amb: float = 25.0, dt: float = 1.0):
    """Generate synthetic slow frames following T(t) = T_amb +
    (P/hA)·(1 − exp(−t·hA/(m·c)))."""
    tau = m * c / hA
    dT_inf = P / hA

    def _iter(duration_s: int, iec_rise_limit_k: float) -> Iterator[SlowFrame]:
        n = int(duration_s / dt) + 1
        for i in range(n):
            t = i * dt
            T = T_amb + dT_inf * (1 - float(np.exp(-t / tau)))
            yield SlowFrame(t_s=float(t), T_fan=T - 3.0, T_shaft=T,
                             T_cable=T - 1.5, T_amb=T_amb,
                             V=230.0, I=1.5, P=P)
            if (T - T_amb) >= iec_rise_limit_k:
                return
    return _iter


def synthetic_vib_source(rms_g: float = 0.02, fs: float = 100.0):
    """Zero-mean Gaussian vibration source with given RMS."""
    def _iter(duration_s: int) -> Iterator[VibFrame]:
        rng = np.random.default_rng(0)
        n = int(duration_s * fs)
        for i in range(n):
            yield VibFrame(t_s=i / fs, a_g=float(rng.normal(0.0, rms_g)))
    return _iter
