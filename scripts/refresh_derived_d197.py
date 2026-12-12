"""D-197: refresh a motor's derived JSONs (tpqi, diagnostics, summary) through
the CURRENT code — the same path as opening the motor in the app (resume) —
after D-184…D-196 changed the engine. Every file it may overwrite is first
copied to <name>.pre_d197.json (R7). Raw CSVs are never touched.

Usage:  QT_QPA_PLATFORM=offscreen "$PY" scripts/refresh_derived_d197.py <motor_dir> [...]
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PyQt6.QtWidgets import QApplication, QInputDialog, QMessageBox  # noqa: E402

from app.calibration import CalibrationStore  # noqa: E402
from app.corrections import CtCalibration  # noqa: E402
from app.inspection import InspectionResult  # noqa: E402
from app.inspection import to_ctx_dict as inspection_to_ctx  # noqa: E402
from app.storage import MotorFolder, MotorId, Nameplate  # noqa: E402
from app.ui.test_screen import TestScreen  # noqa: E402

TOUCHED = ("tpqi.json", "diagnostics.json", "summary.json")
_INS_KEYS = {"motor_id", "operator_id", "dated", "answers", "numeric",
             "run_cap_delta_pct", "all_answered", "unanswered_keys"}


def refresh(motor_dir: Path) -> dict:
    motor_dir = Path(motor_dir)
    for name in TOUCHED:
        p = motor_dir / name
        b = motor_dir / name.replace(".json", ".pre_d197.json")
        if p.exists() and not b.exists():
            shutil.copy2(p, b)
    base = motor_dir.parents[1]
    mf = MotorFolder(base, MotorId.parse(motor_dir.name))
    np_ = Nameplate.from_dict(json.loads((motor_dir / "nameplate.json").read_text()))
    cal = CalibrationStore(base).latest_ct() or CtCalibration()
    s = TestScreen(mf, np_, cal, resuming=True)
    s.pzem_source = "usb"                       # all 2026-10-24+ motors: USB PZEM (D-156)
    ins = json.loads((motor_dir / "inspection.json").read_text())
    for k, v in inspection_to_ctx(InspectionResult(**{k: v for k, v in ins.items()
                                                      if k in _INS_KEYS})).items():
        setattr(s.engine.ctx, k, v)
    s._auto_refresh_derived_files(reason="resume", alert_on_new_finding=False)
    s._write_summary_only()
    mf.log("D-197: tpqi/diagnostics/summary refreshed through the current code "
           "(previous copies: *.pre_d197.json)")
    d = json.loads((motor_dir / "diagnostics.json").read_text())
    sm = json.loads((motor_dir / "summary.json").read_text())
    return {"top": [(h["fault_id"], round(h["confidence"])) for h in d["ranked"][:3]],
            "plain": d.get("plain_text", "")[:160], "band_status": sm.get("band_status")}


if __name__ == "__main__":
    app = QApplication.instance() or QApplication(sys.argv)
    # Headless: never block on a modal (resume can ask questions).
    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)  # type: ignore[method-assign]
    QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)  # type: ignore[method-assign]
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.No)  # type: ignore[method-assign]
    QInputDialog.getText = staticmethod(lambda *a, **k: ("", False))  # type: ignore[method-assign]
    QInputDialog.getItem = staticmethod(lambda *a, **k: ("unknown", False))  # type: ignore[method-assign]
    for arg in sys.argv[1:]:
        print(Path(arg).name, json.dumps(refresh(Path(arg)), ensure_ascii=False))
