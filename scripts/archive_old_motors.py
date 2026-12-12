"""D-172: move motors tested before 2026-10-24 into the archive.

Those motors ran on firmware/code with known faults (D-147…D-171). They are
kept byte-for-byte, out of every TPQI / score / fleet listing (all of which
read <base>/data/ only), and can be re-run later through the current code:

    "$PY" -m app.historical_replay ~/Desktop/TPQI_Data/archive/pre_2026-10-24

Usage:  "$PY" scripts/archive_old_motors.py [base_dir]   (default ~/Desktop/TPQI_Data)
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_DATA_DIR, KKTC_TZ  # noqa: E402
from app.storage import _ID_RX  # noqa: E402

CUTOFF = date(2026, 10, 24)          # first day on firmware D163+ / PZEM on USB
ARCHIVE_REL = Path("archive") / "pre_2026-10-24"


def _hashes(d: Path) -> dict[str, str]:
    return {str(p.relative_to(d)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(d.rglob("*")) if p.is_file()}


def archive_old_motors(base: Path) -> list[str]:
    data, arch = Path(base) / "data", Path(base) / ARCHIVE_REL
    old = []
    for p in sorted(data.iterdir()) if data.exists() else []:
        m = _ID_RX.match(p.name)
        if p.is_dir() and m and date(int(m[3]), int(m[2]), int(m[1])) < CUTOFF:
            old.append(p)
    clash = [p.name for p in old if (arch / p.name).exists()]
    if clash:
        raise FileExistsError(f"already in the archive, nothing moved: {clash}")
    if not old:
        return []
    arch.mkdir(parents=True, exist_ok=True)
    man_path = arch / "MANIFEST.json"
    man = json.loads(man_path.read_text()) if man_path.exists() else {"motors": {}}
    for p in old:
        before = _hashes(p)
        shutil.move(str(p), str(arch / p.name))
        if _hashes(arch / p.name) != before:
            raise OSError(f"{p.name}: hash mismatch after move — check {arch / p.name}")
        man["motors"][p.name] = before
    man["archived_at"] = datetime.now(KKTC_TZ).isoformat(timespec="seconds")
    man["reason"] = "D-172: tested before 2026-10-24 on firmware/code with known faults"
    man_path.write_text(json.dumps(man, indent=1))
    (arch / "README.md").write_text(
        "# Archived motors (D-172)\n\n"
        "Tested before 2026-10-24 on firmware/code with known faults (DEVIATIONS_LOG "
        "D-147…D-171). Kept byte-for-byte (SHA-256 per file in MANIFEST.json), hidden "
        "from TPQI, scores and fleet statistics.\n\n"
        "Re-run through the current software:\n\n"
        '    "$PY" -m app.historical_replay "<this folder>"\n\n'
        "To restore one to the live fleet, move its folder back into data/.\n")
    return [p.name for p in old]


if __name__ == "__main__":
    base = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DATA_DIR
    moved = archive_old_motors(base)
    print(f"archived {len(moved)}: {moved} → {base / ARCHIVE_REL}")
