"""D-102: stamp every existing per-motor vibration output with
`dlpf_applied: false` so downstream readers know the content is
alias-contaminated per D-100.

Scans the motor folders under ~/Desktop/TPQI_Data/data/, adds
`{"dlpf_applied": false, "alias_note": "<ALIAS_CONTAMINATION_NOTE>"}`
to every JSON that carries vibration primitives:
  installation_test.json  (vib_ratio / sound_ratio)
  diagnostics.json         (vib_broadband_rms_g, vib_band_rms_*_g, etc.)
  sub_study_d.json         (mounting_ratio via band RMS)

Idempotent — will not double-stamp files that already carry
`dlpf_applied: false`.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.vibration_metrics import ALIAS_CONTAMINATION_NOTE

TARGET_FILES = ("installation_test.json", "diagnostics.json",
                 "sub_study_d.json", "vibration_metrics.json",
                 "burst_analysis.json")


def stamp_one(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        return f"SKIP {path}: {e}"
    if not isinstance(data, dict):
        return f"SKIP {path}: top-level not a dict"
    if data.get("dlpf_applied") is False and data.get("alias_note"):
        return f"OK   {path}: already stamped"
    data["dlpf_applied"] = False
    data["alias_note"] = ALIAS_CONTAMINATION_NOTE
    # Preserve original as a backup if not already present
    bak = path.with_suffix(path.suffix + ".pre_d102")
    if not bak.exists():
        bak.write_text(json.dumps(json.loads(path.read_text(encoding="utf-8")),
                                    indent=2), encoding="utf-8")
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return f"STAMP {path}"


def main(root: str | Path) -> int:
    root = Path(root)
    stamped = 0
    for motor_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        for name in TARGET_FILES:
            p = motor_dir / name
            if p.exists():
                print(stamp_one(p))
                stamped += 1
    return stamped


if __name__ == "__main__":
    from pathlib import Path as _P
    root = _P.home() / "Desktop/TPQI_Data/data"
    n = main(root)
    print(f"\n{n} vibration-carrying JSONs processed.")
