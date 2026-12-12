"""Thin wrapper (D-225): the app does this when you create a motor. Kept for the record.

    "$PY" -m scripts.link_retest NEW_ID ORIGINAL_ID retest|after_rewind|twin|seeded_fault [note]
"""
from __future__ import annotations

import sys
from pathlib import Path

from app.field_ops import link_motor


def main(argv: list[str], root: Path = Path.home() / "Desktop/TPQI_Data") -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    ok, msg = link_motor(root, argv[0], argv[1], argv[2], " ".join(argv[3:]))
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
