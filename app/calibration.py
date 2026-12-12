"""Calibration section (COWORK §10). Every cross-check writes a dated JSON."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Optional

from .config import KKTC_TZ
from .corrections import CtCalibration


class CalibrationStore:
    def __init__(self, base_dir: Path):
        self.dir = Path(base_dir) / "calibration"
        self.dir.mkdir(parents=True, exist_ok=True)

    def _save(self, kind: str, payload: dict) -> Path:
        """D-131: never overwrite an earlier record (two saves in the same
        minute shared a name) and never leave a half-written file: unique
        second-resolution name (+ _2, _3 …), written via temp + os.replace.
        Names still sort chronologically for latest_ct()."""
        stem = f"{kind}_{datetime.now(KKTC_TZ).strftime('%Y%m%d_%H%M%S')}"
        p, n = self.dir / f"{stem}.json", 2
        while p.exists():
            p, n = self.dir / f"{stem}_{n}.json", n + 1
        tmp = p.with_name(p.name + ".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, indent=2)); fh.flush(); os.fsync(fh.fileno())
        os.replace(tmp, p)
        return p

    # ---- CT vs clamp
    def save_ct(self, cal: CtCalibration) -> Path:
        return self._save("ct", asdict(cal))

    def latest_ct(self) -> Optional[CtCalibration]:
        files = sorted(self.dir.glob("ct_*.json"))
        if not files:
            return None
        try:
            data = json.loads(files[-1].read_text(encoding="utf-8"))
            return CtCalibration(**data)
        except (ValueError, TypeError) as e:
            # D-132: an unreadable newest record means NO valid calibration
            # (outputs refused) — never a startup crash, and never a silent
            # fall-back to an older file that may belong to another PZEM.
            logging.getLogger("tpqi.calibration").error(
                f"{files[-1].name} unreadable ({e}) — no calibration in force; recalibrate")
            return None






