"""Dataset inventory (D-232): every recorded file, read-only, with quality and comparability flags."""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .analysis import ROOT

UNITS = {"V": "V", "I_pzem": "A (raw, ÷N_loops×gain)", "I": "A", "P": "W", "PF": "1", "HZ": "Hz",
         "T1": "°C", "T2": "°C", "T3": "°C", "T_fan": "°C", "T_shaft": "°C", "T_cable": "°C",
         "ax2": "g", "ay2": "g", "az2": "g", "RPM": "rpm (dead)", "SOUND": "(dead)", "FLOW": "(dead)",
         "E_Wh": "Wh", "t_s": "s", "t_on_s": "s", "latency_ms": "ms"}
DEAD = ("RPM", "SOUND", "FLOW", "FLOWPULSES", "V_INA", "I_INA", "TAMB")
TIME_COLS = ("kktc_time", "pc_time", "timestamp", "millis")


def _cols(p: Path) -> list[str]:
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt") as f:
        return f.readline().strip().split(",")


def _stream_row(p: Path) -> dict:
    cols = _cols(p)
    new = p.name.startswith("20261024")
    kind = "vibration" if "_vib" in p.name else ("PZEM frames" if "_pzem" in p.name else "slow stream")
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt") as fh:
        n_lines = sum(1 for _ in fh) - 1
    d = pd.read_csv(p, compression="infer", low_memory=False, on_bad_lines="skip")   # count, never repair
    malformed = n_lines - len(d)
    tc = "kktc_time" if "kktc_time" in d else None
    t = pd.to_datetime(d[tc], errors="coerce", format="ISO8601") if tc else pd.Series(dtype="datetime64[ns]")
    dur = (t.max() - t.min()).total_seconds() if t.notna().sum() > 1 else float("nan")
    live = [c for c in cols if c not in DEAD and c not in TIME_COLS and c not in ("pc_mono_s",) and not c.endswith("_age_ms")
            and c not in ("ax1", "ay1", "az1", "alarm")]
    num = d[[c for c in live if c in d]].apply(pd.to_numeric, errors="coerce")
    invalid = 0
    if "I_pzem" in num and "PF" in num:
        invalid = int(((num["I_pzem"] >= 200) | (num["PF"] > 1)).sum())
    if kind == "vibration":
        # ~10 samples share one PC timestamp (burst transfer), so the rate comes from count / span.
        dup_note = "bursts of ~10 samples share one PC timestamp (expected)"
    else:
        dup_note = f"{int(t.duplicated().sum())} duplicate timestamps" if tc else "no timestamp"
    rate = len(d) / dur if dur and np.isfinite(dur) and dur > 0 else float("nan")
    return {
        "file": f"raw/{p.name}", "generation": "new (PC-read PZEM, D-155+)" if new else "old (Jul–Sep, Mega-read PZEM)",
        "kind": kind, "motor": "several (by time of day)" if new else "see archive motor folders",
        "channels": ";".join(live), "units": ";".join(f"{c}[{UNITS.get(c, '?')}]" for c in live),
        "rows": len(d), "span_h": round(dur / 3600, 2) if np.isfinite(dur) else None,
        "rate_hz_overall": round(rate, 2) if np.isfinite(rate) else None,
        "nan_pct": round(100 * float(num.isna().mean().mean()), 2) if len(num.columns) else None,
        "invalid_rows": invalid, "malformed_lines": malformed, "duplicates": dup_note,
        "dead_channels": ";".join(c for c in DEAD if c in cols) or "-",
        "synchronised": "yes: PC clock shared by slow, PZEM and vibration (≥1 s resolution)" if new
                        else "PC clock; current refreshed only every ~3 s",
        "comparable_with_new": "reference set" if new else
        "PF and temperature trends only; I/P used a refused calibration; vibration before 29 Aug aliased",
    }


def _motor_rows(base: Path, gen: str) -> list[dict]:
    rows = []
    for m in sorted(base.glob("*#*")):
        npl = json.loads((m / "nameplate.json").read_text()) if (m / "nameplate.json").exists() else {}
        motor = f"{m.name}: {npl.get('manufacturer') or '?'} {npl.get('p_rated_kw') or '?'} kW"
        for f in sorted(m.glob("raw_*.csv")):
            d = pd.read_csv(f)
            tcol = "t_s" if "t_s" in d else ("t_on_s" if "t_on_s" in d else None)
            span = float(d[tcol].max()) if tcol and len(d) else float("nan")
            on = d[d.I > 0.5] if "I" in d else d
            live = [c for c in d.columns if c not in DEAD]
            rows.append({
                "file": f"{base.name}/{m.name}/{f.name}", "generation": gen, "kind": f"motor run ({f.stem[4:]})",
                "motor": motor, "channels": ";".join(live),
                "units": ";".join(f"{c}[{UNITS.get(c, '?')}]" for c in live), "rows": len(d),
                "span_h": round(span / 3600, 3) if np.isfinite(span) else None,
                "rate_hz_overall": round(len(d) / span, 2) if span and np.isfinite(span) and span > 0 else None,
                "nan_pct": round(100 * float(d[live].isna().mean().mean()), 2),
                "invalid_rows": int((d.I < 0).sum()) if "I" in d else 0, "malformed_lines": 0,
                "duplicates": f"{int(d[tcol].duplicated().sum())} duplicate t" if tcol else "-",
                "dead_channels": ";".join(c for c in DEAD if c in d) or "-",
                "synchronised": "single stream (PC-merged)", "energised_rows": len(on),
                "comparable_with_new": "reference set" if "new" in gen else
                "PF and temperature only (refused calibration for I/P)",
            })
    return rows


def build(root: Path | None = None) -> pd.DataFrame:
    root = Path(root) if root else ROOT
    rows = [_stream_row(p) for p in sorted((root / "raw").glob("2026*")) if p.suffix != ".json"]
    rows += _motor_rows(root / "data", "new (2026-10-24)")
    rows += _motor_rows(root / "archive" / "pre_2026-10-24", "old (archived, D-172)")
    return pd.DataFrame(rows)
