"""Session cache — the safety net for the Back button and unexpected quits.

Any screen can call `save(base_dir, key, dict)` to write its current state
to `~/Desktop/TPQI_Data/.cache/<key>.json`.  The screen calls `load(...)` on
open to repopulate its fields.  When the screen's data is committed to the
real motor folder, it calls `clear(...)`.

Nothing here is opinionated about what a screen stores — the caller shapes
the dict.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional


def _cache_dir(base_dir: Path) -> Path:
    d = Path(base_dir) / ".cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save(base_dir: Path, key: str, data: dict) -> None:
    """Write cache. Atomic — writes to .tmp then rename."""
    p = _cache_dir(base_dir) / f"{key}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def load(base_dir: Path, key: str) -> Optional[dict]:
    p = _cache_dir(base_dir) / f"{key}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def clear(base_dir: Path, key: str) -> None:
    p = _cache_dir(base_dir) / f"{key}.json"
    try:
        p.unlink(missing_ok=True)
    except Exception:
        pass


