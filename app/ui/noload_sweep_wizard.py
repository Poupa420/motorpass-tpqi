"""D-104 / D-210 — no-load variable-voltage sweep wizard (IEEE 114-2010 §7.3.3).

Operator flow (motor UNCOUPLED, variac between mains and the rig):
  1. Set the variac output to the CEILING shown (= min(measured mains, V_rated),
     R12: never above mains). Click Start: the wizard switches the motor ON once
     and keeps it running; it is never started at reduced voltage.
  2. For each step (ceiling, then every 10 V down to the PZEM floor 80 V): turn
     the variac down to the target, click Start. The point is captured only after
     ≥ 20 s AND a steady current (± 5 % over the last 10 s); an unsteady point
     is recorded (R7) but kept out of the fit.
  3. Every frame goes through app.safety_trip.sweep_check: V above the ceiling
     or a current JUMP → SSR off + latched trip; a current RISE → the IEEE 114
     stop point ("further voltage reduction increases the current") → SSR off,
     sweep complete. The general trip (I > I_N, probe > 120 °C) runs in the
     TestScreen on every sample as well.
  4. After switch-off: ISOLATE the motor from mains (unplug — the SSR is not
     isolation), measure the hot winding R with the multimeter at once, type it
     in, click Fit. app.noload_sweep.separate writes the strict lower bound and
     the secondary P_fw split to noload_sweep.json.

Sources are injected so the wizard is testable without the rig.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Callable, Iterator, Optional

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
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

from ..config import KKTC_TZ, SWEEP_MAX_DWELL_S, SWEEP_MIN_HOLD_S
from ..noload_sweep import SweepPoint, separate, sweep_steps
from ..safety_trip import sweep_check

STEADY_WINDOW_S = 10.0
STEADY_TOL_FRAC = 0.05


@dataclass
class SweepFrame:
    """Minimal slow-sample view for the sweep (calibrated, fresh)."""
    t_s: float
    V: float
    I: float
    P: float
    T: tuple = (float("nan"), float("nan"), float("nan"))   # T_fan, T_shaft, T_cable


SweepSource = Callable[[float], Iterator[SweepFrame]]


def _tmax(f: SweepFrame) -> float:
    t = [x for x in f.T if isinstance(x, (int, float)) and math.isfinite(x)]
    return max(t) if t else float("nan")


class NoLoadSweepWizard(QDialog):
    def __init__(self, motor_dir: Path, motor_id: str, *,
                 v_ceiling: float, v_rated: Optional[float],
                 r_cold_ohm: Optional[float], r_cold_temp_c: Optional[float],
                 insulation_class: Optional[str],
                 slow_source: SweepSource,
                 ceiling_source: str = "",
                 parent=None,
                 energise: Optional[Callable[[], object]] = None,
                 de_energise: Optional[Callable[[], object]] = None,
                 trip: Optional[Callable[[str], None]] = None,
                 tripped: Optional[Callable[[], bool]] = None,
                 min_hold_s: float = SWEEP_MIN_HOLD_S,
                 max_dwell_s: float = SWEEP_MAX_DWELL_S) -> None:
        super().__init__(parent)
        self.setWindowTitle("No-load variable-voltage sweep (IEEE 114-2010 §7.3.3, D-210)")
        self.setModal(True)
        self.resize(780, 620)
        self._motor_dir = Path(motor_dir)
        self._motor_id = motor_id
        self._ceiling = float(v_ceiling)
        self._ceiling_src = ceiling_source
        self._v_rated = v_rated
        self._r_cold, self._r_cold_t = r_cold_ohm, r_cold_temp_c
        self._ins = insulation_class
        self._energise, self._de_energise = energise, de_energise
        self._trip, self._tripped = trip, tripped
        self._hold, self._dwell = float(min_hold_s), float(max_dwell_s)
        self._energised_here = False
        self._slow = slow_source
        self._steps = sweep_steps(self._ceiling)
        self._points: list[SweepPoint] = []
        self._rejected: list[dict] = []
        self._i_prev: Optional[float] = None
        self._end_reason: Optional[str] = None
        self._step_ctrls: dict[int, tuple[QPushButton, QProgressBar, QLabel]] = {}
        self.result_path: Optional[Path] = None

        outer = QVBoxLayout(self)
        outer.addWidget(QLabel(
            f"<b>Motor:</b> {motor_id} — <b>UNCOUPLED</b><br>"
            f"<b>Ceiling:</b> {self._ceiling:.1f} V ({ceiling_source}) — never above it (R12)<br>"
            f"<b>Steps:</b> {', '.join(f'{v:.0f}' for v in self._steps)} V · "
            f"<b>hold</b> ≥ {self._hold:.0f} s and steady · timeout {self._dwell:.0f} s"))
        row = QHBoxLayout()
        self._list = QListWidget(); self._list.setMaximumWidth(240)
        for i, v in enumerate(self._steps):
            self._list.addItem(QListWidgetItem(f"⏳  Step {i+1}: {v:.0f} V"))
        self._list.addItem(QListWidgetItem("⏳  Hot R + fit"))
        row.addWidget(self._list)
        self._stack = QStackedWidget()
        for i, v in enumerate(self._steps):
            self._stack.addWidget(self._build_step_page(i, v))
        self._stack.addWidget(self._build_result_page())
        row.addWidget(self._stack, 1)
        outer.addLayout(row, 1)
        self._button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self._button_box.rejected.connect(self.reject)
        outer.addWidget(self._button_box)
        self._go(0)

    # ─── pages
    def _build_step_page(self, idx: int, v_target: float) -> QWidget:
        w = QWidget(); v = QVBoxLayout(w)
        v.addWidget(QLabel(f"<h3>Step {idx+1} / {len(self._steps)} — {v_target:.0f} V</h3>"))
        first = ("Set the variac to the CEILING before Start — the motor is switched ON now."
                 if idx == 0 else "Turn the variac DOWN to this voltage while the motor runs, then Start.")
        v.addWidget(QLabel(first))
        gb = QGroupBox("Progress"); f = QFormLayout(gb)
        pb = QProgressBar(); pb.setRange(0, int(self._dwell))
        lbl = QLabel("waiting"); lbl.setWordWrap(True)
        f.addRow("Time (s)", pb); f.addRow("Status", lbl)
        v.addWidget(gb)
        btn = QPushButton(f"Start step {idx+1} @ {v_target:.0f} V")
        btn.clicked.connect(lambda _c=False, i=idx: self._run_step(i))
        v.addWidget(btn); v.addStretch(1)
        self._step_ctrls[idx] = (btn, pb, lbl)
        return w

    def _build_result_page(self) -> QWidget:
        w = QWidget(); v = QVBoxLayout(w)
        v.addWidget(QLabel(
            "<b>Motor is OFF.</b> UNPLUG it from mains (the SSR is not isolation), then measure the "
            "winding R at once with the multimeter, on the same leads as the cold R. "
            "Leave 0 if not measured — the strict bound then uses the insulation-class temperature."))
        f = QFormLayout()
        self._hot_r = QDoubleSpinBox(); self._hot_r.setRange(0.0, 500.0); self._hot_r.setDecimals(3)
        self._hot_r.setSuffix(" Ω")
        self._hot_s = QDoubleSpinBox(); self._hot_s.setRange(0.0, 3600.0); self._hot_s.setDecimals(0)
        self._hot_s.setSuffix(" s after switch-off")
        f.addRow("Hot winding R", self._hot_r); f.addRow("Read at", self._hot_s)
        v.addLayout(f)
        self._result_label = QLabel("Run the steps first."); self._result_label.setWordWrap(True)
        v.addWidget(self._result_label, 1)
        self._fit_btn = QPushButton("Fit + save noload_sweep.json"); self._fit_btn.setEnabled(False)
        self._fit_btn.clicked.connect(self._finalise)
        v.addWidget(self._fit_btn)
        return w

    def _go(self, index: int) -> None:
        self._stack.setCurrentIndex(index); self._list.setCurrentRow(index)

    def _mark(self, index: int, mark: str = "✅") -> None:
        item = self._list.item(index)
        if item is not None:
            item.setText(item.text().replace("⏳", mark))

    # ─── motor
    def _motor_on(self) -> bool:
        if self._energise is None or self._energised_here:
            return True
        if self._energise() is False:
            QMessageBox.warning(self, "Motor not switched on",
                                "M1 was refused or not delivered (trip latched, I_N unknown, or port closed).")
            return False
        self._energised_here = True
        return True

    def _motor_off(self) -> None:
        if self._energised_here and self._de_energise is not None:
            self._de_energise()
        self._energised_here = False

    def done(self, r: int) -> None:
        self._motor_off()
        super().done(r)

    # ─── capture
    def _run_step(self, idx: int) -> None:
        btn, pb, lbl = self._step_ctrls[idx]
        btn.setEnabled(False)
        if self._end_reason is not None:
            return
        if not self._motor_on():
            btn.setEnabled(True)
            return
        try:
            self._capture_step(idx, pb, lbl)
        except Exception:
            self._motor_off()
            raise
        if idx == len(self._steps) - 1 and self._end_reason is None:
            self._finish("last step done")

    def _finish(self, why: str) -> None:
        """SSR off, remaining steps closed, go to the hot-R page (data kept, R7)."""
        self._motor_off()
        self._end_reason = why
        for k in range(len(self._steps)):
            self._mark(k, "⏹")
        self._go(self._stack.count() - 1)
        self._result_label.setText(f"Sweep ended: {why}\n{len(self._points)} point(s) captured.")
        self._fit_btn.setEnabled(bool(self._points))

    def _capture_step(self, idx: int, pb: QProgressBar, lbl: QLabel) -> None:
        frames: list[SweepFrame] = []
        t0 = None
        for fr in self._slow(self._dwell):
            if self._tripped and self._tripped():
                lbl.setText("SAFETY TRIP — motor switched off by the test screen")
                self._finish("safety trip (see the test screen banner)")
                return
            chk = sweep_check(v=fr.V, i_a=fr.I, v_ceiling=self._ceiling, i_prev_step_a=self._i_prev)
            if chk:
                kind, why = chk
                lbl.setText(why)
                if kind == "trip":
                    if self._trip:
                        self._trip(why)
                    self._finish(f"TRIP: {why}")
                else:
                    self._finish(why)
                return
            t0 = fr.t_s if t0 is None else t0
            frames.append(fr)
            t_rel = fr.t_s - t0
            pb.setValue(int(min(t_rel, self._dwell)))
            lbl.setText(f"V={fr.V:.1f} I={fr.I:.3f} P={fr.P:.1f}  ({len(frames)} samples, {t_rel:.0f} s)")
            if t_rel < self._hold:
                continue
            win = [f for f in frames if f.t_s > fr.t_s - STEADY_WINDOW_S]
            Is = [f.I for f in win]
            med = median(Is)
            if len(win) >= 6 and med > 0 and (max(Is) - min(Is)) / med < STEADY_TOL_FRAC:
                pt = SweepPoint(v=median(f.V for f in win), i=med, p=median(f.P for f in win),
                                t_housing_c=median(_tmax(f) for f in win))
                self._points.append(pt)
                self._i_prev = med
                lbl.setText(f"CAPTURED V={pt.v:.1f} I={pt.i:.3f} P={pt.p:.1f} T={pt.t_housing_c:.1f}")
                self._mark(idx)
                QTimer.singleShot(200, lambda i=idx: self._go(i + 1))
                self._fit_btn.setEnabled(True)
                return
        if len(frames) >= 3:
            tail = frames[-10:]
            self._rejected.append({"step_v": self._steps[idx], "V": median(f.V for f in tail),
                                   "I": median(f.I for f in tail), "P": median(f.P for f in tail),
                                   "reason": "not steady within the dwell"})
            lbl.setText("TIMEOUT — not steady; recorded, NOT used")
            self._mark(idx, "⚠")
            QTimer.singleShot(200, lambda i=idx: self._go(i + 1))
        else:
            lbl.setText(f"INSUFFICIENT samples ({len(frames)}) — retry")
            self._step_ctrls[idx][0].setEnabled(True)

    # ─── fit + save
    def _finalise(self) -> None:
        self._motor_off()
        hot = self._hot_r.value() or None
        sep = separate(self._points, r_cold_ohm=self._r_cold, r_cold_temp_c=self._r_cold_t,
                       v_rated=self._v_rated, insulation_class=self._ins, hot_r_ohm=hot)
        payload = {
            "motor_id": self._motor_id,
            "dated": datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
            "method": "IEEE 114-2010 §7.3.3 variable-voltage no-load test, stator-I²R only (D-210)",
            "v_ceiling_v": self._ceiling, "ceiling_source": self._ceiling_src,
            "points": [p.__dict__ for p in self._points],
            "rejected_unsteady": self._rejected,
            "end_reason": self._end_reason,
            "r_cold_ohm": self._r_cold, "r_cold_temp_c": self._r_cold_t,
            "insulation_class": self._ins,
            "hot_r_ohm": hot, "hot_r_seconds_after_off": self._hot_s.value() if hot else None,
            "current_power_source": "PZEM, CT-calibrated via app.corrections, fresh frames only (D-150)",
            "separation": sep.as_dict(),
            # compatibility key for main._open_cross_validation: P_fw only when RESOLVED
            "intercept_w": sep.p_fw_w,
        }
        self.result_path = self._motor_dir / "noload_sweep.json"
        if self.result_path.exists():                       # R7: never overwrite a sweep
            stamp = datetime.now(KKTC_TZ).strftime("%Y%m%d_%H%M%S")
            self.result_path.rename(self._motor_dir / f"noload_sweep.pre_{stamp}.json")
        self.result_path.write_text(json.dumps(payload, indent=2, default=list))
        hb = sep.headline_lower_bound_w
        self._result_label.setText(
            f"Written: {self.result_path}\n\n"
            f"Total no-load loss P_in at {sep.v_top_v or 0:.1f} V (anchor, no R): {sep.p_in_top_w} W\n"
            f"STRICT LOWER BOUND, no-load rotational loss: "
            f"{'INSUFFICIENT DATA' if hb is None else f'{hb:.1f} W'}  (R_upper: {sep.r_upper_source})\n"
            f"Best estimate (R at housing T): {sep.rotational_best_w} W\n"
            f"P_fw (secondary): {sep.p_fw_w} W — {sep.p_fw_status}; "
            f"IEEE 114 minimum-power check {sep.p_fw_min_power_w} W\n"
            + "\n".join(sep.notes))
        self._mark(self._stack.count() - 1)
        self._fit_btn.setEnabled(False)
        self._button_box.setStandardButtons(QDialogButtonBox.StandardButton.Ok)
        self._button_box.accepted.connect(self.accept)


# ─── source factories ──────────────────────────────────────────────────────
def live_slow_source_from_daily_csv(csv_path: Path, cal=None, poll_s: float = 0.5):
    """Tail today's daily raw CSV (D-149). D-150: I and P CT-calibrated through
    app.corrections; a frame is yielded only when V, I and P are all fresh."""
    from ..config import PZEM_FRESH_AGE_MS
    from .cooling_wizard import _fnum, corrected_ip, tail_daily_csv

    def _iter(duration_s: float) -> Iterator[SweepFrame]:
        for row in tail_daily_csv(csv_path, duration_s, poll_s):
            i, p = corrected_ip(row, cal)
            v_age = _fnum(row, "V_age_ms")
            v = _fnum(row, "V") if math.isfinite(v_age) and 0 <= v_age <= PZEM_FRESH_AGE_MS else float("nan")
            if math.isfinite(v) and math.isfinite(i) and math.isfinite(p):
                yield SweepFrame(t_s=_fnum(row, "millis") / 1000.0, V=v, I=i, P=p,
                                 T=(_fnum(row, "T_fan"), _fnum(row, "T_shaft"), _fnum(row, "T_cable")))
    return _iter


def synthetic_slow_source(v_target: float, i_steady: float, p_steady: float,
                          dt: float = 0.2, t_c: float = 30.0):
    """Steady synthetic frames at one voltage (tests / dry run)."""
    def _iter(duration_s: float) -> Iterator[SweepFrame]:
        for k in range(int(duration_s / dt) + 1):
            yield SweepFrame(t_s=k * dt, V=v_target, I=i_steady, P=p_steady, T=(t_c, t_c, t_c))
    return _iter
