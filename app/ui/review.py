"""Data Review — two views (COWORK §13).

- Shop view: one motor, TPQI gauge + big tiles + plain notes.
- Analysis view: cross-motor plots — TPQI distribution etc.

Simple, offline. Uses matplotlib for report-friendly export.
"""

from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..storage import find_all_motor_ids
from .widgets import SensorTile, TpqiGauge

try:
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
    from matplotlib.figure import Figure
    _MPL = True
except ImportError:
    _MPL = False


class ReviewScreen(QWidget):
    back_clicked = pyqtSignal()

    def __init__(self, base_dir: Path, parent=None):
        super().__init__(parent)
        self.base_dir = Path(base_dir)

        v = QVBoxLayout(self); v.setContentsMargins(20, 12, 20, 12)
        title_row = QHBoxLayout()
        t = QLabel("Data Review")
        f = QFont(); f.setPointSize(24); f.setBold(True); t.setFont(f)
        t.setStyleSheet("color:#eee;")
        back = QPushButton("← Back"); back.setStyleSheet(_BTN_MUTED)
        back.clicked.connect(self.back_clicked.emit)
        title_row.addWidget(t); title_row.addStretch(1); title_row.addWidget(back)
        v.addLayout(title_row)

        tabs = QTabWidget()
        tabs.addTab(self._build_shop(),      "Shop view")
        tabs.addTab(self._build_analysis(),  "Analysis view")
        v.addWidget(tabs)

    # ---- shop view
    def _build_shop(self) -> QWidget:
        w = QWidget(); h = QHBoxLayout(w); h.setContentsMargins(0, 8, 0, 0)
        self._motor_list = QListWidget()
        self._motor_list.addItems(find_all_motor_ids(self.base_dir))
        self._motor_list.setStyleSheet(_LIST_STYLE)
        self._motor_list.currentTextChanged.connect(self._load_shop)
        h.addWidget(self._motor_list, 1)

        # Right-hand side is a nested QTabWidget so the operator can flip
        # between the TPQI gauge (screening view) and the D-37 diagnostic
        # findings (rule-based causal reasoning).
        from .diagnostics_tab import DiagnosticsFindingsTab
        inner_tabs = QTabWidget()
        # ---- TPQI screening tab (existing content) ----
        card = QWidget(); c = QVBoxLayout(card); c.setContentsMargins(20, 0, 0, 0)
        self._shop_title = QLabel(""); self._shop_title.setStyleSheet("color:#eee;font-size:20px;font-weight:600;")
        c.addWidget(self._shop_title)
        self._gauge = TpqiGauge(); c.addWidget(self._gauge)
        tiles = QHBoxLayout()
        self.t_S1 = SensorTile("S_Ra"); self.t_S2 = SensorTile("S_Ic"); self.t_S3 = SensorTile("S_PF")
        for t in (self.t_S1, self.t_S2, self.t_S3):
            tiles.addWidget(t)
        c.addLayout(tiles)
        self._notes = QLabel(""); self._notes.setStyleSheet("color:#8fbcff;")
        self._notes.setWordWrap(True); c.addWidget(self._notes)

        # D-72 (Session 3): Mehmet expert 0-100 grade slider.  Persists
        # to <motor>/expert_grade.json.  Feeds the fleet validation
        # dataset (D-45 refit rule at N=30).
        mehmet_row = QHBoxLayout()
        self._mehmet_lbl = QLabel("Mehmet grade: —")
        self._mehmet_lbl.setStyleSheet("color:#f0ad4e; font-weight:600;")
        self._mehmet = QSlider(Qt.Orientation.Horizontal)
        self._mehmet.setRange(0, 100); self._mehmet.setSingleStep(5)
        self._mehmet.setStyleSheet(
            "QSlider::groove:horizontal{height:6px; background:#333; border-radius:3px;}"
            "QSlider::handle:horizontal{background:#f0ad4e; width:14px;"
            " margin:-4px 0; border-radius:7px;}")
        self._mehmet.valueChanged.connect(self._on_mehmet_change)
        self._mehmet_save = QPushButton("Save"); self._mehmet_save.setStyleSheet(_BTN_MUTED)
        self._mehmet_save.clicked.connect(self._save_mehmet)
        mehmet_row.addWidget(self._mehmet_lbl)
        mehmet_row.addWidget(self._mehmet, 1)
        mehmet_row.addWidget(self._mehmet_save)
        c.addLayout(mehmet_row)

        # D-70: certification gate (G-11 + G-12)
        cert_btn = QPushButton("Check Certification (G-11 / G-12)")
        cert_btn.setStyleSheet(_BTN_MUTED)
        cert_btn.clicked.connect(self._check_certification)
        c.addWidget(cert_btn)

        c.addStretch(1)
        export = QPushButton("Export PNG"); export.setStyleSheet(_BTN_MUTED)
        export.clicked.connect(self._export_shop)
        c.addWidget(export)
        inner_tabs.addTab(card, "TPQI")
        # ---- Diagnostic Findings tab (D-37) ----
        self._diag_tab = DiagnosticsFindingsTab(self.base_dir)
        inner_tabs.addTab(self._diag_tab, "Diagnostic Findings")

        h.addWidget(inner_tabs, 3)
        return w

    def _load_shop(self, motor_id: str):
        if not motor_id: return
        self._current_motor = motor_id
        # D-37: cascade the selection into the Diagnostic Findings tab so
        # switching motors updates both tabs simultaneously.
        if getattr(self, "_diag_tab", None) is not None:
            try:
                self._diag_tab.set_motor(motor_id)
            except Exception:
                pass
        # D-72: restore Mehmet grade if previously saved.
        eg_path = self.base_dir / "data" / motor_id / "expert_grade.json"
        if eg_path.exists():
            try:
                v = int(json.loads(eg_path.read_text()).get("grade_0_100", 0))
                self._mehmet.blockSignals(True); self._mehmet.setValue(v); self._mehmet.blockSignals(False)
                self._mehmet_lbl.setText(f"Mehmet grade: {v}")
            except Exception:
                pass
        else:
            self._mehmet.blockSignals(True); self._mehmet.setValue(0); self._mehmet.blockSignals(False)
            self._mehmet_lbl.setText("Mehmet grade: —")
        try:
            data = json.loads((self.base_dir / "data" / motor_id / "tpqi.json").read_text())
        except FileNotFoundError:
            self._shop_title.setText(f"{motor_id} — no TPQI file")
            self._gauge.set_value(None); return
        # D-188: a band is only FINAL when every protocol step is done.
        try:
            status = json.loads((self.base_dir / "data" / motor_id / "summary.json")
                                .read_text()).get("band_status") or "PROVISIONAL — protocol status unknown"
        except (OSError, ValueError):
            status = "PROVISIONAL — protocol status unknown"
        try:      # D-199: v2 rewind-equivalence verdict is the primary result
            v2 = json.loads((self.base_dir / "data" / motor_id / "tpqi_v2.json").read_text())
        except (OSError, ValueError):
            v2 = {}
        self._shop_title.setText(f"{motor_id} — TPQI v2: {v2.get('verdict', 'not computed')} — {status}")
        self._gauge.set_value(data.get("tpqi"), data.get("band", "—"))
        self.t_S1.set(f"{data.get('s_ra', 0):.0f}")
        self.t_S2.set(f"{data.get('s_ic', 0):.0f}")
        self.t_S3.set(f"{data.get('s_pf', 0):.0f}")
        inp = data.get("inputs", {})
        veto = " · VETO on a sub-score" if data.get("veto_triggered") else ""
        # K7 (D-96) suppress ± u display at plateau; show MC empirical CI
        # instead as the honest uncertainty.
        unc = data.get("uncertainty") or {}
        gum = unc.get("gum") or {}
        mc  = unc.get("monte_carlo") or {}
        plateau = bool(gum.get("plateau_flag") or unc.get("disagreement_flag"))
        if mc:
            unc_line = (f"MC 95 % CI [{mc.get('tpqi_ci95_low')}, "
                        f"{mc.get('tpqi_ci95_high')}]  ·  "
                        f"{mc.get('band_confidence','')}")
        elif gum.get("u_tpqi") is not None and not plateau:
            unc_line = f"± {gum.get('u_tpqi'):.1f}"
        elif plateau:
            unc_line = "plateau — ± u not defensible (see MC CI)"
        else:
            unc_line = ""
        self._notes.setText(
            f"R = {inp.get('R_meas_ohm', 0):.2f} Ω  (ratio {inp.get('R_ratio')})\n"
            f"I_NL = {inp.get('I_NL_A', 0):.2f} A  (ratio {inp.get('I_ratio')})\n"
            f"Steady-state PF = {inp.get('PF_steady_state', inp.get('PF_coldstart'))}{veto}\n"
            f"{unc_line}\n"
            "Gauge = TPQI v1 score: LEGACY, not validated (D-199). "
            + " ".join((v2.get("reasons") or [])[:2])
        )

    # D-72: Mehmet slider callbacks
    def _on_mehmet_change(self, v: int):
        self._mehmet_lbl.setText(f"Mehmet grade: {v}")

    def _save_mehmet(self):
        motor = getattr(self, "_current_motor", None)
        if not motor:
            QMessageBox.information(self, "No motor", "Pick a motor first.")
            return
        from datetime import datetime

        from ..config import KKTC_TZ
        eg_path = self.base_dir / "data" / motor / "expert_grade.json"
        payload = {
            "grade_0_100": int(self._mehmet.value()),
            "dated": datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
            "grader": "Mehmet (workshop chief)",
            "scale": "0=fail through service to 100=indistinguishable-from-new (D-72)",
        }
        eg_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        QMessageBox.information(self, "Saved", f"Grade {payload['grade_0_100']} → {eg_path.name}")

    def _check_certification(self):
        motor = getattr(self, "_current_motor", None)
        if not motor:
            QMessageBox.information(self, "No motor", "Pick a motor first.")
            return
        from ..certification_gate import evaluate_certification
        base = self.base_dir / "data" / motor
        tpqi_dict = diag_dict = mech_obs = ack = None
        try: tpqi_dict = json.loads((base / "tpqi.json").read_text())
        except FileNotFoundError: pass
        try: diag_dict = json.loads((base / "diagnostics.json").read_text())
        except FileNotFoundError: pass
        try:
            summ = json.loads((base / "summary.json").read_text())
            mech_obs = summ.get("mechanical_observations")
            ack = summ.get("acknowledged_advisories")
        except FileNotFoundError: pass
        v = evaluate_certification(tpqi_dict, diag_dict, mech_obs, ack)
        if v.ok:
            QMessageBox.information(self, "Certification OK",
                "No blockers.\nMotor is eligible for endorsement certificate.")
        else:
            msg = "BLOCKED:\n" + "\n".join(f"• {b}" for b in v.blockers)
            QMessageBox.warning(self, "Certification Blocked", msg)

    def _export_shop(self):
        motor = self._motor_list.currentItem()
        if not motor:
            QMessageBox.information(self, "No motor", "Pick a motor first."); return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save PNG", f"{motor.text()}_shop.png", "PNG (*.png)")
        if not path: return
        pix = self.grab()
        pix.save(path, "PNG")
        QMessageBox.information(self, "Saved", f"Saved to {path}")

    # ---- analysis view
    def _build_analysis(self) -> QWidget:
        if not _MPL:
            w = QWidget(); v = QVBoxLayout(w)
            v.addWidget(QLabel("matplotlib not available."))
            return w
        w = QWidget(); v = QVBoxLayout(w)
        fig = Figure(figsize=(10, 6), facecolor="#181818")
        canvas = FigureCanvas(fig)
        v.addWidget(canvas)
        row = QHBoxLayout()
        refresh = QPushButton("Refresh"); refresh.setStyleSheet(_BTN_MUTED)
        refresh.clicked.connect(lambda: self._redraw(fig, canvas))
        export = QPushButton("Export master CSV"); export.setStyleSheet(_BTN_MUTED)
        export.clicked.connect(self._export_csv)
        row.addStretch(1); row.addWidget(refresh); row.addWidget(export)
        v.addLayout(row)
        self._redraw(fig, canvas)
        return w

    def _redraw(self, fig, canvas):
        fig.clear()
        tpqis = []
        for mid in find_all_motor_ids(self.base_dir):
            p = self.base_dir / "data" / mid / "tpqi.json"
            if p.exists():
                try:
                    d = json.loads(p.read_text())
                    tpqis.append(d.get("tpqi"))
                except Exception:
                    pass
        ax = fig.add_subplot(111, facecolor="#181818")
        ax.set_title("TPQI distribution", color="#eee")
        ax.hist(tpqis or [0], bins=range(0, 101, 5), color="#5cb85c", edgecolor="#111")
        ax.set_xlabel("TPQI", color="#eee"); ax.set_ylabel("motors", color="#eee")
        ax.tick_params(colors="#eee")
        for sp in ax.spines.values(): sp.set_color("#444")
        ax.axvspan(0, 40, alpha=0.10, color="#d9534f")
        ax.axvspan(40, 70, alpha=0.10, color="#f0ad4e")
        ax.axvspan(70, 100, alpha=0.10, color="#5cb85c")
        canvas.draw()

    def _export_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save master CSV",
                                                "master.csv", "CSV (*.csv)")
        if not path: return
        import csv
        rows = [["motor_id","tpqi_v2_verdict","tpqi_v2_rli","tpqi_v1_legacy","band","band_status","s_ra","s_ic","s_pf",
                 "R_meas","I_NL","PF_steady_state"]]
        for mid in find_all_motor_ids(self.base_dir):
            p = self.base_dir / "data" / mid / "tpqi.json"
            if not p.exists(): continue
            try:
                d = json.loads(p.read_text()); inp = d.get("inputs", {})
                sp = p.parent / "summary.json"
                st = (json.loads(sp.read_text()).get("band_status") if sp.exists() else None) or "unknown"
                v2p = p.parent / "tpqi_v2.json"
                v2 = json.loads(v2p.read_text()) if v2p.exists() else {}
                rows.append([mid, v2.get("verdict", "not computed"),
                             (v2.get("comparison") or {}).get("rli"), d.get("tpqi"), d.get("band"), st,
                             d.get("s_ra"), d.get("s_ic"), d.get("s_pf"),
                             inp.get("R_meas_ohm"), inp.get("I_NL_A"),
                             inp.get("PF_steady_state", inp.get("PF_coldstart"))])
            except Exception:
                continue
        with open(path, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh); w.writerows(rows)
        QMessageBox.information(self, "Saved", f"Wrote {len(rows)-1} rows to {path}")


_LIST_STYLE = (
    "QListWidget { background:#111; color:#eee; border:1px solid #333;"
    "  border-radius:6px; padding:4px;}"
    "QListWidget::item:selected { background:#2b5f2b; }"
)
_BTN_MUTED = (
    "QPushButton { background:#333; color:#eee; font-size:14px;"
    "  border:1px solid #555; border-radius:6px; padding:8px 16px;}"
)
