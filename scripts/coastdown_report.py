"""D-214: coast-down time after every switch-off, per motor, from the day's raw
CSVs (no new hardware). Writes <motor>/coastdown.json (an earlier one is kept
as coastdown.pre_<stamp>.json, R7). Rank-only: rotor inertia is unknown.

    "$PY" -m scripts.coastdown_report [TPQI_Data root] [motor ...]

Run boundaries come from the motor's session_log.txt step stamps ("no-load
completed", "operational stopped", "cycling completed"); the switch-off is the
last fresh PZEM frame with current before the current drops to ~0.
"""
from __future__ import annotations

import json
import re
import statistics as st
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from app.coastdown import coast_down, window_rms
from app.config import KKTC_TZ, PZEM_FRESH_AGE_MS

STAMP = re.compile(r"^\[(?P<t>[^\]]+)\] .*\((?P<what>no-load completed|no-load stopped[^)]*|operational stopped|cycling completed)\)")
LOOKBACK_S = {"cycling completed": 300.0}
I_ON_A, I_OFF_A = 0.3, 0.05      # raw PZEM A: clearly running / clearly off


def _epoch(series) -> np.ndarray:
    return pd.to_datetime(series, format="ISO8601").map(lambda x: x.timestamp()).to_numpy(dtype=float)


def events_for_motor(motor: Path) -> list[tuple[str, float, str]]:
    out = []
    for line in (motor / "session_log.txt").read_text(errors="replace").splitlines():
        m = STAMP.match(line)
        if m:
            t = datetime.fromisoformat(m["t"])
            out.append((t.strftime("%Y%m%d"), t.timestamp(), m["what"]))
    return out


def analyse_motor(root: Path, motor: Path) -> dict:
    evs = events_for_motor(motor)
    res, cache = [], {}
    for day, t_stamp, what in evs:
        slow_p, vib_p = root / "raw" / f"{day}.csv", root / "raw" / f"{day}_vib.csv"
        if not (slow_p.exists() and vib_p.exists()):
            res.append({"step": what, "refused_reason": f"raw CSVs for {day} not on disk"})
            continue
        if day not in cache:
            s = pd.read_csv(slow_p, usecols=["kktc_time", "I_pzem", "I_age_ms"])
            s = s[(s["I_age_ms"] >= 0) & (s["I_age_ms"] <= PZEM_FRESH_AGE_MS)]
            v = pd.read_csv(vib_p, usecols=["kktc_time", "ax2", "ay2", "az2"])
            cache[day] = (_epoch(s["kktc_time"]), s["I_pzem"].to_numpy(float),
                          _epoch(v["kktc_time"]), v[["ax2", "ay2", "az2"]].to_numpy(float))
        ts, i, tv, a = cache[day]
        lo = t_stamp - LOOKBACK_S.get(what, 120.0)
        idx = np.where((ts >= lo) & (ts <= t_stamp + 5))[0]
        offs = [k for k in idx[:-1] if i[k] > I_ON_A and i[k + 1] < I_OFF_A]
        if not offs:
            res.append({"step": what, "refused_reason": "no switch-off found before the step stamp"})
            continue
        for k in offs:
            t_off = float(ts[k])
            on = k
            while on > 0 and i[on - 1] > I_OFF_A:
                on -= 1
            _, fl = window_rms(tv, a, ts[on] - 12.0, ts[on] - 2.0)
            floor = float(np.nanmedian(fl)) if np.any(np.isfinite(fl)) else None
            nxt = [ts[j] for j in range(k + 1, len(ts)) if i[j] > I_ON_A]
            cd = coast_down(tv, a, t_off, floor, nxt[0] if nxt else None)
            res.append({"step": what, "t_off": datetime.fromtimestamp(t_off, KKTC_TZ).isoformat(timespec="milliseconds"),
                        **{kk: vv for kk, vv in cd.as_dict().items() if kk != "t_off_s"}})
    ok = [r["coast_s"] for r in res if r.get("coast_s") is not None]
    return {"motor": motor.name, "method": "EQ-47 vibration-envelope coast-down (D-214) — RANK-ONLY, inertia unknown",
            "events": res, "n_valid": len(ok), "coast_s_median": round(st.median(ok), 2) if ok else None,
            "status": "OK" if ok else "INSUFFICIENT DATA — no valid coast-down event"}


def main(argv: list[str]) -> int:
    root = Path(argv[0]) if argv else Path.home() / "Desktop/TPQI_Data"
    names = set(argv[1:])
    stamp = datetime.now(KKTC_TZ).strftime("%Y%m%d_%H%M%S")
    for m in sorted(p for p in (root / "data").glob("*/") if (p / "session_log.txt").exists()):
        if names and m.name not in names:
            continue
        r = analyse_motor(root, m)
        p = m / "coastdown.json"
        if p.exists() and json.loads(p.read_text()) != json.loads(json.dumps(r)):
            p.rename(m / f"coastdown.pre_{stamp}.json")              # R7: changed → keep the old one
        p.write_text(json.dumps(r, indent=2))
        print(f"{m.name:<12} valid {r['n_valid']}/{len(r['events'])}  median {r['coast_s_median']} s  "
              + "; ".join(f"{e['step'][:10]}:{e.get('coast_s') or e.get('refused_reason')}" for e in r["events"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
