"""Thin wrapper (D-225): the app does this under Calibration → Meter phase check.

    "$PY" -m scripts.phase_check V_volts I_amps P_watts [CAP_uF] [note]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from app.field_ops import phase_check


def main(argv: list[str], root: Path = Path.home() / "Desktop/TPQI_Data") -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    v, i, p = (float(x) for x in argv[:3])
    r = phase_check(root, v, i, p, float(argv[3]) if len(argv) > 3 else None, " ".join(argv[4:]))
    print(json.dumps(r, indent=2))
    return 0 if not r["redo_reasons"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
