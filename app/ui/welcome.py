"""Welcome screen — greets, shows KKTC clock, START button, live progress tally."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import methodology
from ..config import KKTC_TZ
from ..storage import find_all_motor_ids


class _MiniHistogram(QWidget):
    """Small horizontal TPQI-band bar showing LOW / MED / HIGH counts."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.low = self.med = self.high = 0
        self.setMinimumHeight(30)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_counts(self, low: int, med: int, high: int):
        self.low, self.med, self.high = low, med, high
        self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width(); h = self.height()
        total = max(1, self.low + self.med + self.high)
        x = 0
        for count, colour in ((self.low,  QColor(217, 83, 79)),
                               (self.med,  QColor(240, 173, 78)),
                               (self.high, QColor(92, 184, 92))):
            seg = int(w * count / total)
            p.fillRect(x, 0, seg, h, colour)
            if seg > 30:
                p.setPen(QColor(20, 20, 20))
                p.drawText(x + 6, int(h * 0.65), f"{count}")
            x += seg


class WelcomeScreen(QWidget):
    start_clicked = pyqtSignal()

    def __init__(self, base_dir: Path | None = None,
                 operator_name: str = "Aboubakr", parent=None):
        super().__init__(parent)
        self.base_dir = Path(base_dir) if base_dir else None
        v = QVBoxLayout(self); v.setContentsMargins(60, 40, 60, 40)

        title = QLabel(f"Welcome, {operator_name}")
        f = QFont(); f.setPointSize(30); f.setBold(True)
        title.setFont(f); title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("color:#eee;")

        subtitle = QLabel("TPQI · Rewound Motor Diagnostic Station")
        f2 = QFont(); f2.setPointSize(15)
        subtitle.setFont(f2); subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setStyleSheet("color:#8fbcff;")

        # Workshop attribution
        workshop = QLabel("HASTEKNK BOBİNAJ VE ELEKTRİK")
        wf = QFont(); wf.setPointSize(11); wf.setBold(True)
        workshop.setFont(wf); workshop.setAlignment(Qt.AlignmentFlag.AlignCenter)
        workshop.setStyleSheet("color:#f0ad4e; letter-spacing:2px; padding-top:4px;")

        # D-41 audit fix #1: Classifier-mode banner. TPQI cannot be called
        # "validated" until fleet data has been collected (Hanley & McNeil 1982).
        # Banner auto-hides when CLASSIFIER_MODE flips to "validated".
        from ..config import CLASSIFIER_MODE, CLASSIFIER_MODE_AUTOFLIP_N
        self._classifier_banner = QLabel()
        self._classifier_banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if CLASSIFIER_MODE == "provisional":
            self._classifier_banner.setText(
                f"⚠ PROVISIONAL CLASSIFIER — n &lt; {CLASSIFIER_MODE_AUTOFLIP_N}. "
                "TPQI numbers are a screening index, not validated probabilities. "
                "See DEVIATIONS_LOG D-41.")
            self._classifier_banner.setStyleSheet(
                "color:#f8d478; background:#3a2f14; border:1px solid #6b5b2a;"
                " border-radius:5px; padding:6px 10px; font-size:11px;"
                " font-weight:600;")
        else:
            self._classifier_banner.setVisible(False)

        self._clock = QLabel(""); self._clock.setAlignment(Qt.AlignmentFlag.AlignCenter)
        f3 = QFont(); f3.setPointSize(20); f3.setBold(True); self._clock.setFont(f3)
        self._clock.setStyleSheet("color:#f0ad4e; font-family: Consolas,Menlo,monospace;")

        # ---- Live progress panel
        prog = QFrame(); prog.setStyleSheet(
            "QFrame { background:#181818; border:1px solid #333; border-radius:8px;"
            "  padding:14px;}")
        pv = QVBoxLayout(prog)
        row_top = QHBoxLayout()
        self._n_lbl = QLabel("0"); self._n_lbl.setStyleSheet(
            "color:#eee; font-size:44px; font-weight:800;")
        n_wrap = QVBoxLayout()
        n_wrap.addWidget(self._n_lbl)
        n_wrap.addWidget(QLabel(
            "<span style='color:#888;font-size:11px;'>motors tested</span>"))
        row_top.addLayout(n_wrap)
        row_top.addSpacing(30)
        self._avg_lbl = QLabel("—"); self._avg_lbl.setStyleSheet(
            "color:#5cb85c; font-size:44px; font-weight:800;")
        avg_wrap = QVBoxLayout(); avg_wrap.addWidget(self._avg_lbl)
        avg_wrap.addWidget(QLabel(
            "<span style='color:#888;font-size:11px;'>average TPQI</span>"))
        row_top.addLayout(avg_wrap); row_top.addStretch(1)
        pv.addLayout(row_top)
        self._hist = _MiniHistogram(); pv.addWidget(self._hist)
        self._band_lbl = QLabel(""); self._band_lbl.setStyleSheet(
            "color:#8fbcff; font-size:12px;")
        pv.addWidget(self._band_lbl)

        # Sprint indicator (Kanban + Scrum — see docs/METHODOLOGY.md)
        pv.addSpacing(6)
        self._sprint_lbl = QLabel("")
        self._sprint_lbl.setStyleSheet(
            "color:#8fbcff; font-size:12px; font-weight:600; letter-spacing:1px;")
        pv.addWidget(self._sprint_lbl)

        # Sub-study rows
        pv.addSpacing(10)
        sub_header = QLabel("SUB-STUDY PROGRESS")
        sub_header.setStyleSheet("color:#888; font-size:10px; font-weight:700;"
                                   " letter-spacing:1px; padding-top:6px;")
        pv.addWidget(sub_header)
        row_style = ("color:#eee; font-family: Consolas,Menlo,monospace;"
                     " font-size:14px; padding:2px 0;")
        self._sub_pi = QLabel(""); self._sub_pi.setStyleSheet(row_style); pv.addWidget(self._sub_pi)
        self._sub_cy = QLabel(""); self._sub_cy.setStyleSheet(row_style); pv.addWidget(self._sub_cy)
        self._sub_sb = QLabel(""); self._sub_sb.setStyleSheet(row_style); pv.addWidget(self._sub_sb)
        self._sub_ex = QLabel(""); self._sub_ex.setStyleSheet(row_style); pv.addWidget(self._sub_ex)

        start = QPushButton("START — test a motor")
        start.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        start.setMinimumHeight(72)
        start.setStyleSheet(
            "QPushButton { background:#5cb85c; color:#111; font-size:24px;"
            "  font-weight:800; border:none; border-radius:12px; }"
            "QPushButton:hover { background:#4cae4c; }"
        )
        start.clicked.connect(self.start_clicked.emit)

        v.addWidget(title); v.addWidget(subtitle); v.addWidget(workshop)
        v.addWidget(self._classifier_banner)
        v.addSpacing(16); v.addWidget(self._clock)
        v.addSpacing(20); v.addWidget(prog)
        v.addStretch(1); v.addWidget(start)

        self._timer = QTimer(self); self._timer.setInterval(1500)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._tick()

    def _tick(self):
        now = datetime.now(KKTC_TZ)
        self._clock.setText(now.strftime("%a %d %b %Y   %H:%M:%S KKTC"))
        self._refresh_progress()

    def _refresh_progress(self):
        if not self.base_dir:
            return

        low = med = high = 0
        total_tpqi = 0.0; n_with_score = 0

        # Per-sub-study tallies
        n_pi = 0; sum_pi = 0.0
        n_cyc = 0; sum_drift = 0.0
        n_subb = 0; sum_eta = 0.0
        n_expert = 0

        motors = find_all_motor_ids(self.base_dir)
        for mid in motors:
            folder = Path(self.base_dir) / "data" / mid
            # TPQI band
            try:
                d = json.loads((folder / "tpqi.json").read_text(encoding="utf-8"))
                band = d.get("band")
                tpqi = d.get("tpqi")
                if tpqi is not None:
                    total_tpqi += tpqi; n_with_score += 1
                if band == "LOW":  low  += 1
                elif band == "MED":  med  += 1
                elif band == "HIGH": high += 1
            except Exception:
                pass
            # PI
            try:
                d = json.loads((folder / "pi_test.json").read_text(encoding="utf-8"))
                pi = d.get("pi")
                if pi is not None:
                    n_pi += 1; sum_pi += pi
            except Exception: pass
            # Cycling
            try:
                d = json.loads((folder / "cycling_test.json").read_text(encoding="utf-8"))
                drift = d.get("max_drift_pct")
                if drift is not None:
                    n_cyc += 1; sum_drift += drift
            except Exception: pass
            # Sub-B efficiency
            try:
                d = json.loads((folder / "sub_b_efficiency.json").read_text(encoding="utf-8"))
                eta = d.get("eff_combined")
                if eta is not None:
                    n_subb += 1; sum_eta += eta
            except Exception: pass
            # Expert
            if (folder / "expert_grade.json").exists():
                n_expert += 1

        n = low + med + high
        target = 100                        # KR3 in project OKRs

        self._n_lbl.setText(f"{n} / {target}")
        self._avg_lbl.setText(f"{total_tpqi / n_with_score:.0f}" if n_with_score else "—")
        self._hist.set_counts(low, med, high)
        self._band_lbl.setText(f"LOW: {low}   ·   MED: {med}   ·   HIGH: {high}")

        # Sub-study substrate — one row per sub-study
        def fmt(count, denom, extra=""):
            base = f"{count} / {denom}"
            return f"{base}    {extra}" if extra else base

        self._sub_pi.setText("PI test"       + " " * 8 + fmt(n_pi,  n,
            f"avg PI = {sum_pi / n_pi:.2f}"       if n_pi  else ""))
        self._sub_cy.setText("Cycling"       + " " * 8 + fmt(n_cyc, n,
            f"avg drift = {sum_drift / n_cyc:.1f} %" if n_cyc else ""))
        self._sub_sb.setText("Sub-B η"       + " " * 8 + fmt(n_subb, n,
            f"avg η = {sum_eta / n_subb:.1f} %"   if n_subb else ""))
        self._sub_ex.setText("Mehmet grade"  + " " * 4 + fmt(n_expert, n))

        # ---- Sprint tracker
        try:
            from datetime import datetime

            from ..config import KKTC_TZ
            sn = methodology.sprint_number_for(datetime.now(KKTC_TZ).date())
            s_start, s_end = methodology.sprint_range(sn)
            # Count motors tested this sprint
            n_sprint = 0
            for mid in motors:
                p = Path(self.base_dir) / "data" / mid / "summary.json"
                if not p.exists(): continue
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                    if d.get("methodology", {}).get("sprint_number") == sn:
                        n_sprint += 1
                except Exception:
                    continue
            self._sprint_lbl.setText(
                f"SPRINT {sn}   ·   {n_sprint} motors this sprint   "
                f"·   {s_start.strftime('%d %b')} → {s_end.strftime('%d %b')}   "
                f"·   Kanban WIP limit {methodology.WIP_LIMIT}")
        except Exception:
            pass
