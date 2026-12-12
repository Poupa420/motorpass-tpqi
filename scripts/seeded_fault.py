"""Thin wrapper (D-225): the app does this under Shop day → Seeded-fault result.

    "$PY" -m scripts.seeded_fault BASE_ID SEEDED_ID DELTA_R_OHM [WIRE_LENGTH_M]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from app.field_ops import seeded_fault


def main(argv: list[str], root: Path = Path.home() / "Desktop/TPQI_Data") -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    ok, r = seeded_fault(root, Path(argv[0]).name, Path(argv[1]).name, float(argv[2]),
                         float(argv[3]) if len(argv) > 3 else None)
    print(json.dumps(r, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
