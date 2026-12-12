"""D-199/D-200: recompute each motor's loss split (cold-R reference temperature,
D-200) from its raw CSVs and write TPQI v2 (tpqi_v2.json) through the app's own
resume path. Every file that can be overwritten is first copied to
<name>.pre_d199.json (R7); raw CSVs are never touched.

Usage: QT_QPA_PLATFORM=offscreen "$PY" scripts/recompute_d199.py <motor_dir> [...]
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from refresh_derived_d197 import refresh  # noqa: E402  (headless resume + summary, D-197)

from app.calibration import CalibrationStore  # noqa: E402
from app.corrections import CtCalibration  # noqa: E402
from app.main import _capture_rows  # noqa: E402
from app.storage import MotorFolder, MotorId, Nameplate  # noqa: E402
from app.ui.test_screen import TestScreen  # noqa: E402

TOUCHED = ("noload_loss.json", "operational_loss.json", "waste_no_load.json", "waste_loaded.json",
           "tpqi.json", "diagnostics.json", "summary.json", "tpqi_v2.json")


def recompute(motor_dir: Path) -> dict:
    for n in TOUCHED:
        p = motor_dir / n
        b = motor_dir / n.replace(".json", ".pre_d199.json")
        if p.exists() and not b.exists():
            shutil.copy2(p, b)
    base = motor_dir.parents[1]
    mf = MotorFolder(base, MotorId.parse(motor_dir.name))
    np_ = Nameplate.from_dict(json.loads((motor_dir / "nameplate.json").read_text()))
    s = TestScreen(mf, np_, CalibrationStore(base).latest_ct() or CtCalibration(), resuming=True)
    s.pzem_source = "usb"
    # I/P in the per-motor CSVs are already corrected with the capture calibration
    # (D-116); the current calibration is refused (age), so no rescale is applied.
    if (motor_dir / "raw_noload.csv").exists():
        s._write_noload_waste_from_rows(_capture_rows(motor_dir / "raw_noload.csv"))
    if (motor_dir / "raw_operational.csv").exists():
        s._write_loaded_waste_from_rows(_capture_rows(motor_dir / "raw_operational.csv"))
    out = refresh(motor_dir)                       # tpqi / diagnostics / tpqi_v2 / summary
    v2 = json.loads((motor_dir / "tpqi_v2.json").read_text())
    nl = json.loads((motor_dir / "noload_loss.json").read_text())
    mf.log("D-199/D-200: loss split re-derived with the cold-R reading temperature; TPQI v2 written "
           "(previous copies: *.pre_d199.json)")
    return {"v2": v2["verdict"], "p_cfw_noload": nl.get("core_friction_windage_w"),
            "r_hot": nl.get("r_hot_ohm"), "measured": v2["measured"], "band_status": out["band_status"]}


if __name__ == "__main__":
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv)
    import refresh_derived_d197 as r197
    r197.QMessageBox.information = staticmethod(lambda *a, **k: r197.QMessageBox.StandardButton.Ok)  # type: ignore[method-assign]
    r197.QMessageBox.warning = staticmethod(lambda *a, **k: r197.QMessageBox.StandardButton.Ok)  # type: ignore[method-assign]
    r197.QMessageBox.question = staticmethod(lambda *a, **k: r197.QMessageBox.StandardButton.No)  # type: ignore[method-assign]
    r197.QInputDialog.getText = staticmethod(lambda *a, **k: ("", False))  # type: ignore[method-assign]
    r197.QInputDialog.getItem = staticmethod(lambda *a, **k: ("unknown", False))  # type: ignore[method-assign]
    for a in sys.argv[1:]:
        print(Path(a).name, json.dumps(recompute(Path(a)), ensure_ascii=False))
