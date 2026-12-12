"""D-184 backfill: recompute Sub-D phase vibration for motors whose phase was
discarded by the D-176 'any failed window' rule, from the logged raw vib CSV,
with the app's own functions (R6: live_window_rms_mm_s, compute_installation)
and the D-184 rule (≥ INSTALL_MIN_CLEAN_FRAC clean windows). The original
installation_test.json is kept as installation_test.pre_d184.json (R7).

Usage: "$PY" scripts/backfill_d184_subd.py 24102026#2 24102026#3
"""
import json
import shutil
import sys
from collections import deque
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
import audit_3motors as A  # noqa: E402  (raw readers only)

from app.config import INSTALL_MIN_CLEAN_FRAC, INSTALL_SETTLE_S, KKTC_TZ  # noqa: E402
from app.installation_test import InstallationRun, compute_installation  # noqa: E402
from app.vibration_metrics import live_window_rms_mm_s  # noqa: E402

DATA = Path.home() / "Desktop/TPQI_Data"
events = A.relay_events((DATA / "logs/app.log").read_text(errors="ignore").splitlines())

for mid in sys.argv[1:]:
    m = DATA / "data" / mid
    p = m / "installation_test.json"
    ins = json.loads(p.read_text())
    t_end = datetime.fromisoformat(ins["dated"])
    wins = A.vib_windows(events, t_end, settle=0.0)            # app windows start at energise
    runs = []
    for (a, b), key in zip(wins, ("anchored", "unanchored")):
        rows = A.load_vib(DATA / "raw" / f"{t_end:%Y%m%d}_vib.csv", a, b)
        buf, good, bad, t0 = deque(maxlen=100), [], 0, rows[0][0]
        for t, x, y, z in rows:                                 # same feed as MainWindow
            buf.append((x if x is not None else float("nan"), y if y is not None else float("nan"),
                        z if z is not None else float("nan")))
            if len(buf) >= 20 and t - t0 >= INSTALL_SETTLE_S:
                v, _ = live_window_rms_mm_s(buf)
                if v is None:
                    bad += 1
                else:
                    good.append(v)
        good.sort()
        ok = good and len(good) >= INSTALL_MIN_CLEAN_FRAC * (len(good) + bad)
        vib = (good[len(good) // 2] if len(good) % 2 else (good[len(good) // 2 - 1] + good[len(good) // 2]) / 2) if ok else None
        old = ins[key]
        runs.append(InstallationRun(condition=key, vib_rms_mm_s=vib, mic_level_adc=old["mic_level_adc"],
                                    duration_s=old["duration_s"], n_samples=len(good),
                                    housing_c_end=old["housing_c_end"]))
        print(f"{mid} {key}: app stored {old['vib_rms_mm_s']} → {vib}  ({len(good)} clean / {bad} glitched windows)")
    res = compute_installation(*runs).as_dict()
    res["dated"] = ins["dated"]
    res["d184_backfill"] = (f"{datetime.now(KKTC_TZ).isoformat(timespec='seconds')}: vibration recomputed from "
                            "raw/YYYYMMDD_vib.csv (relay-ACK windows, app live_window_rms_mm_s, D-184 ≥ "
                            f"{INSTALL_MIN_CLEAN_FRAC:.0%} clean-window rule); original kept in installation_test.pre_d184.json")
    bak = m / "installation_test.pre_d184.json"
    if not bak.exists():
        shutil.copy2(p, bak)
    p.write_text(json.dumps(res, indent=2))
    s = json.loads((m / "summary.json").read_text())
    s["installation_test"] = res
    (m / "summary.json").write_text(json.dumps(s, indent=2, default=str))
    with open(m / "session_log.txt", "a") as fh:
        fh.write(f"[{datetime.now(KKTC_TZ).isoformat(timespec='seconds')}] D-184 backfill: Sub-D "
                 f"{res['verdict']} — vib ratio {res['vib_ratio']}, sound ratio {res['sound_ratio']} "
                 "(recomputed from logged raw vibration)\n")
    print(f"   → {res['verdict']}  vib_ratio {res['vib_ratio']}  sound_ratio {res['sound_ratio']}  max_ratio {res['max_ratio']}")
