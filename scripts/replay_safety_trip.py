"""D-209: replay every recorded run through app.safety_trip — a healthy run
must never trip (no nuisance trip on shop day). Read-only (R7).

    "$PY" -m scripts.replay_safety_trip [~/Desktop/TPQI_Data]
"""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

from app.safety_trip import INRUSH_BLANK_S, SafetyTrip

RUNS = ("raw_coldstart.csv", "raw_noload.csv", "raw_operational.csv", "raw_cycling.csv")


def _f(x: str) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return float("nan")


def replay_motor(folder: Path) -> list[dict]:
    try:
        i_n = json.loads((folder / "nameplate.json").read_text()).get("i_rated_a")
    except (OSError, ValueError):
        i_n = None
    out = []
    for name in RUNS:
        p = folder / name
        if not p.exists():
            continue
        rows = list(csv.DictReader(p.open()))
        trip, prev_cycle, trips = SafetyTrip(), None, []
        max_ratio = max_t = float("-inf")
        for r in rows:
            t = _f(r.get("t_on_s") if "t_on_s" in r else r.get("t_s"))
            cyc = r.get("cycle")
            if cyc != prev_cycle:          # every cycle is a fresh M1 → new blank
                trip.reset(); prev_cycle = cyc
            i = _f(r.get("I")); temps = [_f(r.get(k)) for k in ("T_fan", "T_shaft", "T_cable")]
            if t >= INRUSH_BLANK_S and i_n and math.isfinite(i):
                max_ratio = max(max_ratio, i / i_n)
            max_t = max([max_t] + [x for x in temps if math.isfinite(x)])
            why = trip.check(since_on_s=t, i_a=i, i_fresh=True, temps_c=temps, i_rated_a=i_n)
            if why and not trips:
                trips.append(f"t={t:.1f}s {why}")
        out.append({"motor": folder.name, "run": name, "rows": len(rows), "i_rated_a": i_n,
                    "armed": SafetyTrip.armed_for(i_n),
                    "max_I_over_IN_after_blank": None if max_ratio == float("-inf") else round(max_ratio, 3),
                    "max_probe_c": None if max_t == float("-inf") else round(max_t, 1),
                    "trip": trips[0] if trips else None})
    return out


def main(root: Path) -> int:
    folders = sorted([*(root / "data").glob("*/"), *(root / "archive").glob("*/*/")])
    res = [r for f in folders if (f / "nameplate.json").exists() for r in replay_motor(f)]
    for r in res:
        print(f"{r['motor']:<14} {r['run']:<20} n={r['rows']:<5} I_N={r['i_rated_a']!s:<5} "
              f"armed={r['armed']!s:<5} maxI/I_N={r['max_I_over_IN_after_blank']!s:<6} "
              f"maxT={r['max_probe_c']!s:<6} trip={r['trip']}")
    # Archive motors (pre-2026-10-24, D-172) ran on the burned-out PZEM unit whose
    # CT calibration is refused (D-116): 24072026#1 reads 1.02·I_N there and
    # 0.90·I_N on the same GAMAK motor on 2026-10-24 — a calibration artefact,
    # reported but not used to tune the threshold (D-209).
    live = [r for r in res if r["trip"] and r["motor"] in {f.name for f in (root / "data").glob("*/")}]
    print(f"\n{len(live)} trip(s) on current-calibration motors; "
          f"{sum(1 for r in res if r['trip']) - len(live)} on archive motors (refused calibration).")
    return 1 if live else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "Desktop/TPQI_Data"))
