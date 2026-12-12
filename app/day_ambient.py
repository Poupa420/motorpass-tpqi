"""D-155: workshop ambient for the day, from the three MAX6675 probes.

The DHT22 was removed (it disabled interrupts and broke the firmware clock).
At the first app start of a day, before the motor is energised, the motor
on the bench is at room temperature, so the housing probes read ambient.
The first DAY_WINDOW_S of valid samples are taken; the ambient is the median
of all readings, accepted only if the three probes' medians agree within
MAX_SPREAD_C (a motor still warm from yesterday shows a spread or a drift).
The result — or the reason it was refused — is written once per day to
raw/YYYYMMDD_ambient.json and used for every test that day.
"""
from __future__ import annotations

import json
import math
import statistics
from datetime import datetime
from pathlib import Path
from typing import Optional

from .config import KKTC_TZ

DAY_WINDOW_S = 30.0     # UNSOURCED: 150 slow samples at 5 Hz
MAX_SPREAD_C = 2.0      # UNSOURCED engineering choice (probe-to-probe agreement at rest)


class DayAmbient:
    def __init__(self, raw_dir: Path):
        self.raw_dir = Path(raw_dir)
        self._samples: list[tuple[float, float, float]] = []
        self._t0: Optional[float] = None
        self._done = False
        self._rec = self._load()

    def _path(self) -> Path:
        return self.raw_dir / f"{datetime.now(KKTC_TZ):%Y%m%d}_ambient.json"

    def _load(self) -> Optional[dict]:
        try:
            return json.loads(self._path().read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None

    def value(self) -> Optional[float]:
        if self._rec is None or self._rec.get("date") != f"{datetime.now(KKTC_TZ):%Y%m%d}":
            self._rec = self._load()
        v = (self._rec or {}).get("ambient_c")
        return None if v is None else float(v)

    def feed(self, t_s: float, temps: tuple[float, float, float], motor_ever_on: bool) -> None:
        """One slow sample (PC monotonic seconds, the three probe temps)."""
        if self._done or self._load() is not None:
            self._done = True
            return
        if motor_ever_on:                       # too late: the motor may have warmed the probes
            self._write(None, "motor energised before the day's ambient capture finished")
            return
        if not all(math.isfinite(t) for t in temps):
            return
        if self._t0 is None:
            self._t0 = t_s
        self._samples.append(temps)
        if t_s - self._t0 < DAY_WINDOW_S:
            return
        med = [statistics.median(s[k] for s in self._samples) for k in range(3)]
        spread = max(med) - min(med)
        if spread > MAX_SPREAD_C:
            self._write(None, f"probes disagree by {spread:.2f} °C (> {MAX_SPREAD_C}): motor not at room temperature",
                        med, spread)
        else:
            self._write(round(statistics.median(t for s in self._samples for t in s), 2), None, med, spread)

    def _write(self, v: Optional[float], refused: Optional[str], med=None, spread=None) -> None:
        self._done = True
        self._rec = {"date": f"{datetime.now(KKTC_TZ):%Y%m%d}", "ambient_c": v,
                     "refused_reason": refused,
                     "source": "median of MAX6675 T_fan/T_shaft/T_cable before the first energise of the day",
                     "probe_medians_c": med, "spread_c": None if spread is None else round(spread, 2),
                     "n_samples": len(self._samples), "window_s": DAY_WINDOW_S,
                     "captured_at": datetime.now(KKTC_TZ).isoformat(timespec="seconds")}
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self._path().write_text(json.dumps(self._rec, indent=2), encoding="utf-8")
