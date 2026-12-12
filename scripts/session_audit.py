"""Independent post-session audit of one motor folder (D-117).

    "$PY" scripts/session_audit.py ~/Desktop/TPQI_Data/data/<motor_id> [--clamp-tol-pct 3]

Inputs: the black-box raw log (<data root>/raw/YYYYMMDD.csv[.gz] — every
serial sample, raw PZEM I/P), the per-motor CSVs, and every JSON in the
folder. Each derived number it checks is re-derived from raw by code written
here: it imports NOTHING from the app except scoring constants
(app/config.py), so an app bug cannot vouch for itself.

Writes AUDIT.md into the motor folder. Every check is PASS, FAIL or
INSUFFICIENT DATA with evidence; missing input is never a PASS (R8).
Exit code 1 if any check FAILs.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import gzip
import json
import math
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pandera.pandas as pa
from pandera.errors import SchemaErrors

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import (  # constants only — no app computation is imported
    ASSUMED_HOURS_PER_YEAR,
    BAND_LOW_MAX,
    BAND_MED_MAX,
    COLDSTART_PF_TARGET_S,
    COLDSTART_PF_WINDOW_S,
    COPPER_REF_TEMP_C,
    IR_MIN_MOHM,
    KKTC_TZ,
    NL_STEADY_WINDOW_S,
    TPQI_TARGETS,
    W_IC,
    W_PF,
    W_RA,
)

FRESH_AGE_MS = 3000      # SOURCED — D-114 Lock 3 age budget (3.0 s)
HELD_S = 3.0             # SOURCED — same budget, applied to identical-value runs (pre-D-112 data)
PZEM_CLASS = 0.005       # SOURCED — PZEM-004T v3.0 ±0.5 % of reading (as cited in app/uncertainty.py)
COPPER_K = 234.5         # SOURCED — copper inferred-zero-resistance temperature, IEEE 112 (app/power_analysis.r_hot)
ONSET_A = 0.30           # restated from state_machine._COLDSTART_ONSET_THRESHOLD_A (D-31 current-onset anchor)
OFFSET_TOL_S = 1.0       # UNSOURCED — allowed drift between per-motor t_s and black-box clock within a segment
GAP_S = 1.0              # UNSOURCED — black-box gap that counts as a stream dropout (stream is 5 Hz)
P_VI_TOL = 0.02          # UNSOURCED — P ≤ V·I·(1+tol); 4 × the 0.5 % class
LOOKAHEAD = 25           # rows (5 s) a per-motor row may skip ahead in the black box
ANCHOR_K = 50            # rows used to anchor a per-motor segment in the black box
RESYNC_K = 5             # exact consecutive matches needed to re-sync after a gap (e.g. PAUSE)
JSON_ABS_TOL = 0.011     # JSON values are rounded to 2–3 decimals by the app

PM_FILES = ["raw_coldstart.csv", "raw_noload.csv", "raw_operational.csv",
            "raw_pump.csv", "raw_cycling.csv"]
RENAME = {"T1": "T_fan", "T2": "T_shaft", "T3": "T_cable", "I_pzem": "I_raw"}
KEY = ["V", "PF", "T_fan", "T_shaft", "T_cable"]   # pass-through fields, identical in both logs
AGES = ["V_age_ms", "I_age_ms", "P_age_ms", "PF_age_ms", "HZ_age_ms"]

T_RANGE = pa.Check.in_range(-50, 1400)   # matches validator RANGE["T"]
BB_SCHEMA = pa.DataFrameSchema({
    "kktc_time": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d\d-\d\dT")),
    "millis": pa.Column(int, pa.Check.ge(0)),
    "V": pa.Column(float, pa.Check.in_range(0, 300)),
    "I_raw": pa.Column(float, pa.Check.in_range(0, 1000)),
    "P": pa.Column(float, pa.Check.ge(0)),
    "PF": pa.Column(float, pa.Check.in_range(0, 1.0)),
    "HZ": pa.Column(float, pa.Check.in_range(0, 70)),
    "T_fan": pa.Column(float, T_RANGE, nullable=True),
    "T_shaft": pa.Column(float, T_RANGE, nullable=True),
    "T_cable": pa.Column(float, T_RANGE, nullable=True),
    "TAMB": pa.Column(float, pa.Check.in_range(-50, 80), nullable=True),
    **{a: pa.Column(int, pa.Check.ge(-1), required=False) for a in AGES},
}, coerce=True)
PM_SCHEMA = pa.DataFrameSchema({
    "V": pa.Column(float, pa.Check.in_range(0, 300)),
    "I": pa.Column(float, pa.Check.in_range(-1, 1000), nullable=True),   # NaN = refused (D-116)
    "P": pa.Column(float, pa.Check.ge(-1), nullable=True),
    "PF": pa.Column(float, pa.Check.in_range(0, 1.0)),
    "T_fan": pa.Column(float, T_RANGE, nullable=True),
    "T_shaft": pa.Column(float, T_RANGE, nullable=True),
    "T_cable": pa.Column(float, T_RANGE, nullable=True),
    "t_s": pa.Column(float, pa.Check.ge(0), required=False),
    "t_on_s": pa.Column(float, pa.Check.ge(0), required=False),
    "cycle": pa.Column(int, pa.Check.ge(1), required=False),
    "state": pa.Column(str, pa.Check.isin(["steady", "settling"]), required=False),
}, coerce=True)
REF_SCHEMA = pa.DataFrameSchema({
    "kktc_time": pa.Column(str, pa.Check.str_matches(r"^\d{4}-\d\d-\d\dT")),
    "clamp_a": pa.Column(float, pa.Check.in_range(0, 100)),
    "clamp_position": pa.Column(str, pa.Check.isin(["single_conductor"])),
    "pzem_i_raw": pa.Column(float, pa.Check.ge(0), nullable=True),
    "i_age_ms": pa.Column(float, pa.Check.ge(-1), nullable=True),
    "pzem_i_true": pa.Column(float, nullable=True),
}, coerce=True)


@dataclass
class Check:
    name: str
    verdict: str          # PASS / FAIL / INSUFFICIENT DATA
    summary: str
    evidence: list[str] = field(default_factory=list)


def _f(x, nd=4) -> str:
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{nd}g}" \
        if isinstance(x, float) else str(x)


def read_rows(path: Path) -> tuple[list[str], list[list[str]], int]:
    """Header + rows whose field count matches the header, + count of the rest."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as fh:
        r = csv.reader(fh)
        hdr = next(r, [])
        good, bad = [], 0
        for row in r:
            if len(row) == len(hdr):
                good.append(row)
            elif row:
                bad += 1
    return hdr, good, bad


def frame(hdr: list[str], rows: list[list[str]]) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=hdr).rename(columns=RENAME)
    df["key"] = ["|".join(r) for r in df[[c for c in KEY if c in df]].itertuples(index=False, name=None)]
    for c in df.columns:
        if c not in ("kktc_time", "key", "state", "phase", "src"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def validate(schema: pa.DataFrameSchema, df: pd.DataFrame, name: str, bad: int) -> Check:
    cols = [c for c in schema.columns if c in df]
    try:
        schema.select_columns(cols).validate(df[cols], lazy=True)
        missing = [c for c, col in schema.columns.items() if col.required and c not in df]
        if missing or bad:
            return Check(f"Schema: {name}", "FAIL", f"missing {missing}, {bad} malformed rows")
        return Check(f"Schema: {name}", "PASS", f"{len(df)} rows, {len(cols)} columns valid")
    except SchemaErrors as e:
        fc = e.failure_cases
        top = fc.groupby(["column", "check"]).size().sort_values(ascending=False)
        ev = [f"{c} · {chk}: {n} rows (e.g. {fc[(fc.column == c) & (fc.check == chk)].failure_case.iloc[0]})"
              for (c, chk), n in top.head(8).items()]
        return Check(f"Schema: {name}", "FAIL", f"{len(fc)} failing cells, {bad} malformed rows", ev)


def segments(df: pd.DataFrame) -> list[tuple[int, int]]:
    """Contiguous runs: a new segment starts where the step clock resets."""
    t = df["t_on_s"] if "t_on_s" in df else df["t_s"]
    brk = (t.diff() < 0).to_numpy()
    if "cycle" in df:
        brk = brk | (df["cycle"].diff() != 0).to_numpy()
    starts = [0] + [i for i in range(1, len(df)) if brk[i]]
    return list(zip(starts, starts[1:] + [len(df)]))


def align(pm_keys: list[str], segs: list[tuple[int, int]], bb_keys: list[str]) -> np.ndarray:
    """Map each per-motor row to its black-box row (or -1). A segment is
    anchored at the black-box position with the longest exact run (so a
    re-appended copy maps onto the SAME samples = duplicate), then walked
    forward allowing ≤ LOOKAHEAD skipped rows; after a longer gap (PAUSE)
    it re-syncs forward on ≥ RESYNC_K exact consecutive matches."""
    index: dict[str, list[int]] = {}
    for i, k in enumerate(bb_keys):
        index.setdefault(k, []).append(i)
    match = np.full(len(pm_keys), -1)
    n_bb = len(bb_keys)

    def best_run(pool: list[int], j: int, b: int) -> tuple[int, int]:
        best, best_n = -1, 0
        for c in pool[:20000]:
            n = 0
            while j + n < min(b, j + ANCHOR_K) and c + n < n_bb and bb_keys[c + n] == pm_keys[j + n]:
                n += 1
            if n > best_n:
                best, best_n = c, n
        return best, best_n

    for a, b in segs:
        pos = -1
        for j in range(a, b):
            cands = index.get(pm_keys[j], [])
            k = bisect.bisect_right(cands, pos)
            if pos >= 0 and k < len(cands) and cands[k] - pos <= LOOKAHEAD:
                match[j] = pos = cands[k]
                continue
            c, n = best_run(cands if pos < 0 else cands[k:], j, b)
            if c >= 0 and (pos < 0 or n >= RESYNC_K):
                match[j] = pos = c
    return match


def runs_s(t: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Durations (s) of runs of identical consecutive values."""
    if len(x) < 2:
        return np.array([])
    brk = np.flatnonzero(np.diff(x) != 0) + 1
    starts = np.r_[0, brk]
    ends = np.r_[brk, len(x)] - 1
    return t[ends] - t[starts]


def tri(actual: float, target: float, tol: float) -> float:
    """Report Eq 4.18–4.21 triangular score, re-implemented: 100 within ±tol,
    linear to 0 at ±3·tol."""
    d = abs(actual - target)
    return 100.0 if d <= tol else 0.0 if d >= 3 * tol else 100.0 * (1 - (d - tol) / (2 * tol))


def json_numbers(obj, prefix="") -> dict[str, float]:
    out: dict[str, float] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(json_numbers(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(json_numbers(v, f"{prefix}[{i}]"))
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out[prefix] = float(obj)
    return out


class Audit:
    def __init__(self, motor_dir: Path, clamp_tol_pct: float):
        self.dir = motor_dir
        self.root = motor_dir.parent.parent
        self.clamp_tol = clamp_tol_pct / 100.0
        self.checks: list[Check] = []
        self.verified: set[str] = set()      # "file:json.path" numbers recomputed here
        self.js = {p.name: json.loads(p.read_text(encoding="utf-8"))
                   for p in sorted(motor_dir.glob("*.json"))}
        self.pm: dict[str, pd.DataFrame] = {}
        self.match: dict[str, np.ndarray] = {}
        self.bb = pd.DataFrame()
        self.cal = None   # (a, b, n, source) the app says its derived outputs used

    # ---- loading -------------------------------------------------------
    def load(self) -> None:
        log = self.dir / "session_log.txt"
        dates = sorted(set(re.findall(r"\[(\d{4})-(\d\d)-(\d\d)T", log.read_text(encoding="utf-8"))
                           if log.exists() else []))
        frames, notes = [], []
        for y, m, d in dates:
            for p in (self.root / "raw" / f"{y}{m}{d}.csv", self.root / "raw" / f"{y}{m}{d}.csv.gz"):
                if p.exists():
                    hdr, rows, bad = read_rows(p)
                    df = frame(hdr, rows)
                    df["src"] = p.name
                    self.checks.append(validate(BB_SCHEMA, df, f"black box {p.name}", bad))
                    frames.append(df)
                    notes.append(f"{p.name} ({len(rows)} rows{' — EMPTY' if not rows else ''}, "
                                 f"{'D-112 ages' if 'I_age_ms' in hdr else 'no ages (pre-D-112)'})")
        self.bb = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
        if len(self.bb):
            self.bb["t"] = pd.to_datetime(self.bb["kktc_time"], format="ISO8601", utc=True)
            self.bb["te"] = (self.bb["t"] - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()
        self.bb_notes = notes or ["no black-box file found for the session dates"]
        for name in PM_FILES:
            p = self.dir / name
            if p.exists():
                hdr, rows, bad = read_rows(p)
                df = frame(hdr, rows)
                self.checks.append(validate(PM_SCHEMA, df, name, bad))
                self.pm[name] = df
        cal = self.js.get("summary.json", {}).get("calibration")
        hist = self.js.get("calibration_used.json", {}).get("history", [])
        if hist and hist[-1].get("calibration") and not hist[-1].get("refused"):
            c = hist[-1]["calibration"]
            self.cal = (c["a"], c["b"], c["n_loops"], f"calibration_used.json ({c.get('unit_label')})")
        elif cal:
            self.cal = (cal["a"], cal["b"], cal["n_loops"], f"summary.json calibration dated {cal.get('dated')}")

    def raw_I(self, name: str) -> np.ndarray:
        """Per-motor rows' current re-derived from the black box with the
        calibration the app says it used (NaN where unmatched)."""
        m = self.match[name]
        out = np.full(len(m), np.nan)
        if self.cal is None:
            return out
        a, b, n, _ = self.cal
        ok = m >= 0
        out[ok] = a * self.bb["I_raw"].to_numpy()[m[ok]] / n + b
        return out

    def raw_P(self, name: str) -> np.ndarray:
        m = self.match[name]
        out = np.full(len(m), np.nan)
        if self.cal is None:
            return out
        a, _, n, _ = self.cal
        ok = m >= 0
        out[ok] = a * self.bb["P"].to_numpy()[m[ok]] / n
        return out

    # ---- checks --------------------------------------------------------
    def check_rows_and_time(self) -> None:
        if not len(self.bb):
            self.checks.append(Check("Rows & timestamps vs black box", "INSUFFICIENT DATA",
                                     "no black-box log for the session dates", self.bb_notes))
            return
        bb_keys = self.bb["key"].tolist()
        te = self.bb["te"].to_numpy()
        millis = self.bb["millis"].to_numpy()
        for name, df in self.pm.items():
            segs = segments(df)
            m = align(df["key"].tolist(), segs, bb_keys)
            self.match[name] = m
            use = Counter(m[m >= 0].tolist())
            dup = sum(v - 1 for v in use.values())
            unmatched = int((m < 0).sum())
            dropped, gaps, resets, max_dev, ev, frozen, gap_ev = 0, 0, 0, 0.0, [], 0, []
            for a, b in segs:
                mm = m[a:b]
                ok = mm >= 0
                if not ok.any():
                    ev.append(f"segment rows {a}–{b - 1}: no black-box match")
                    continue
                lo, hi = mm[ok].min(), mm[ok].max()
                dropped += (hi - lo + 1) - len(set(mm[ok].tolist()))
                tcol = (df["t_on_s"] if "t_on_s" in df else df["t_s"]).to_numpy()[a:b][ok]
                off = te[mm[ok]] - tcol
                dev = float(np.max(np.abs(off - np.median(off))))
                max_dev = max(max_dev, dev)
                dte = np.diff(te[lo:hi + 1])
                gaps += int((dte > GAP_S).sum())
                gap_ev += [f"stream gap {d:.1f} s at {datetime.fromtimestamp(float(te[lo + g]), KKTC_TZ):%H:%M:%S}"
                           for g, d in zip(np.flatnonzero(dte > GAP_S), dte[dte > GAP_S])]
                frozen += int((np.diff(tcol) == 0).sum())
                resets += int((np.diff(millis[lo:hi + 1]) < 0).sum())
                start = datetime.fromtimestamp(float(np.median(off) + tcol[0]), KKTC_TZ)
                ev.append(f"segment rows {a}–{b - 1}: starts {start:%Y-%m-%d %H:%M:%S}, "
                          f"{int(ok.sum())}/{b - a} matched, clock drift {dev:.3f} s")
            if frozen:
                ev.insert(0, f"{frozen} rows repeat the previous row's step time while the black-box clock "
                             "advances — rows kept being recorded with the stopwatch stopped (step time frozen)")
            ev += gap_ev[:5]
            bad = dup or unmatched or dropped or gaps or resets or max_dev > OFFSET_TOL_S
            self.checks.append(Check(
                f"Rows & timestamps: {name}", "FAIL" if bad else "PASS",
                f"{len(df)} rows · {len(segs)} segment(s) · {dup} duplicate · {unmatched} with no "
                f"black-box source · {dropped} black-box samples missing · {gaps} stream gaps "
                f"> {GAP_S} s · {resets} app/reader restarts (millis reset) · max clock drift {max_dev:.3f} s",
                ev[:12] + ([f"… {len(ev) - 12} more segments"] if len(ev) > 12 else [])))

    def check_ages(self) -> None:
        idx = sorted({i for m in self.match.values() for i in m[m >= 0].tolist()})
        if not idx:
            self.checks.append(Check("Per-field ages / held channels", "INSUFFICIENT DATA",
                                     "no per-motor row matched to the black box"))
            return
        bb = self.bb.iloc[idx]
        live = bb[bb["I_raw"] > 0]
        has_ages = all(a in bb for a in AGES) and bb[AGES].notna().all(axis=None)
        ev, bad = [], False
        if has_ages:
            for a in AGES:
                x = live[a].to_numpy()
                stale = int(((x < 0) | (x > FRESH_AGE_MS)).sum())
                bad |= stale > 0
                ev.append(f"{a[:-7]}: p50 {np.median(x):.0f} ms · p95 {np.percentile(x, 95):.0f} ms · "
                          f"max {x.max():.0f} ms · {stale} rows stale (> {FRESH_AGE_MS} ms or never)")
            verdict = "FAIL" if bad else "PASS"
            summary = f"D-112 ages on {len(live)} energised rows"
        else:
            te = self.bb["te"].to_numpy()
            for col, judged in (("V", True), ("I_raw", True), ("P", True), ("PF", False), ("HZ", False)):
                durs = np.concatenate([runs_s(te[g.index.to_numpy()], g[col].to_numpy())
                                       for _, g in live.groupby((live.index.to_series().diff() != 1).cumsum())]
                                      or [np.array([])])
                mx = float(durs.max()) if len(durs) else 0.0
                bad |= judged and mx > HELD_S
                ev.append(f"{col}: longest identical run {mx:.1f} s, p95 "
                          f"{np.percentile(durs, 95) if len(durs) else 0:.1f} s"
                          + ("" if judged else " (not judged: legitimately steady at this resolution)"))
            ev.append("Pre-D-112 capture: no per-field ages. A long identical run means held OR genuinely "
                      "steady — indistinguishable from data alone (D-114 Lock 1).")
            verdict = "FAIL" if bad else "PASS"
            summary = f"held-run analysis on {len(live)} energised rows (no ages recorded)"
        self.checks.append(Check("Per-field ages / held channels", verdict, summary, ev))

    def check_calibration(self) -> None:
        known = [(1.0, 0.0, 8, "default N=8 a=1 b=0")]
        for p in sorted((self.root / "calibration").glob("ct_*.json")):
            c = json.loads(p.read_text(encoding="utf-8"))
            known.append((c["a"], c["b"], c["n_loops"], p.name))
        for h in self.js.get("calibration_used.json", {}).get("history", []):
            if h.get("calibration"):
                c = h["calibration"]
                known.append((c["a"], c["b"], c["n_loops"], f"calibration_used {c.get('unit_label')}"))
        for name, df in self.pm.items():
            m = self.match.get(name)
            if m is None:
                continue
            ok = (m >= 0) & df["I"].notna().to_numpy()
            x = self.bb["I_raw"].to_numpy()[m[ok]]
            y = df["I"].to_numpy()[ok]
            if ok.sum() < 3 or np.ptp(x) == 0:
                self.checks.append(Check(f"Calibration applied: {name}", "INSUFFICIENT DATA",
                                         f"{int(ok.sum())} matched rows with current — cannot fit"))
                continue
            cls = np.full(len(y), "", dtype=object)
            nz = x != 0                      # zero current is calibration-neutral
            for a, b, n, lab in known:
                hit = (cls == "") & nz & (np.abs(y - (a * x / n + b)) < 1e-6)
                cls[hit] = lab
            pk, praw = df["P"].to_numpy()[ok], self.bb["P"].to_numpy()[m[ok]]
            p_bad = 0
            for a, b, n, lab in known:
                sel = cls == lab
                p_bad += int((np.abs(pk[sel] - a * praw[sel] / n) > 1e-4).sum())
            labs = Counter(cls[nz].tolist())
            unexplained = labs.pop("", 0)
            tt = self.bb["kktc_time"].to_numpy()[m[ok]]
            ev = [f"{lab}: {cnt} rows, {tt[cls == lab][0][:19]} → {tt[cls == lab][-1][:19]}"
                  for lab, cnt in labs.items()]
            ev.append(f"{int((~nz).sum())} zero-current rows (neutral) · {unexplained} rows reproduced by NO known "
                      f"calibration · {p_bad} rows where P disagrees with the I calibration")
            ev.append("Capture calibration recorded in calibration_used.json" if "calibration_used.json" in self.js
                      else "Capture calibration NOT recorded (pre-D-116): inferred row by row")
            good = len(labs) == 1 and not unexplained and not p_bad
            summary = (f"every row = {next(iter(labs))}" if good else
                       f"MIXED: {len(labs)} calibrations in one file" if len(labs) > 1 else
                       f"{unexplained} rows unexplained" if unexplained else f"{p_bad} P rows inconsistent")
            self.checks.append(Check(f"Calibration applied: {name}", "PASS" if good else "FAIL", summary, ev))

    def check_inl_pf(self) -> None:
        tp = self.js.get("tpqi.json", {}).get("inputs", {})
        ev, verdict = [], "PASS"
        nl = self.pm.get("raw_noload.csv")
        if nl is None or self.cal is None or "raw_noload.csv" not in self.match:
            self.checks.append(Check("Recompute: I_NL", "INSUFFICIENT DATA",
                                     "need raw_noload.csv, a black-box match and the app's calibration"))
        else:
            i = self.raw_I("raw_noload.csv")
            t = nl["t_s"].to_numpy()
            steady = (nl["state"] == "steady").to_numpy()
            zero = steady & ~(i >= ONSET_A)
            live = steady & (i >= ONSET_A)
            # Two definitions, both re-derived from black-box current:
            #  · live capture (TestEngine, D-136): median of the above-onset
            #    samples in the NL_STEADY_WINDOW_S ending at the FIRST steady row
            #    (that row is the capture instant), within its own run;
            #  · all-steady median (resume fallback / pre-D-138 regeneration).
            d_live = d_all = float("nan")
            if live.any():
                j = int(np.flatnonzero(live)[0])
                a, b = next((a, b) for a, b in segments(nl) if a <= j < b)
                seg = np.zeros(len(nl), dtype=bool); seg[a:b] = True
                win = seg & (t > t[j] - NL_STEADY_WINDOW_S) & (t <= t[j]) & (i >= ONSET_A)
                d_live, d_all = float(np.median(i[win])), float(np.median(i[live]))
            app = tp.get("I_NL_A")
            audit = d_live
            ev.append(f"audit: live-capture window {d_live:.4f} A · all-steady median {d_all:.4f} A "
                      f"(black-box I_raw × {self.cal[3]})")
            self.checks.append(Check(
                "No-load steady flag sanity", "FAIL" if zero.any() else "PASS",
                f"{int(zero.sum())} rows flagged 'steady' while the current is 0 A",
                ["the steady detector accepted a pre-onset zero window; a live capture there stores I_NL = 0"]
                if zero.any() else []))
            if app is None:
                verdict = "INSUFFICIENT DATA"
                ev.append("app: no tpqi.json inputs.I_NL_A to compare")
            else:
                hits = [(name, v) for name, v in (("live-capture window", d_live), ("all-steady median", d_all))
                        if abs(app - v) <= max(PZEM_CLASS * abs(v), 0.002)]
                ok = bool(hits)
                audit = hits[0][1] if hits else d_live
                self.verified.add("tpqi.json:inputs.I_NL_A")
                ev.append(f"app tpqi.json I_NL_A = {app:.4f} A → "
                          + (f"matches the {hits[0][0]} ✓" if ok else "matches NEITHER definition ✗"))
                verdict = "PASS" if ok else "FAIL"
            self.checks.append(Check("Recompute: I_NL", verdict, ev[0], ev[1:]))
            self.audit_inl = audit
        cs = self.pm.get("raw_coldstart.csv")
        if cs is None or "raw_coldstart.csv" not in self.match:
            self.checks.append(Check("Recompute: cold-start PF @5 s", "INSUFFICIENT DATA", "no raw_coldstart.csv"))
            return
        pf_app = tp.get("PF_steady_state")
        if pf_app is None:
            pf_app = (self.js.get("summary.json", {}).get("cold_start_pf_capture") or {}).get("pf_value")
        i = cs["I"].to_numpy()
        vals, ev = [], []
        ages = "PF_age_ms" in self.bb
        for a, b in segments(cs):
            t = cs["t_s"].to_numpy()[a:b]
            on = np.flatnonzero(i[a:b] >= ONSET_A)
            if not len(on):
                ev.append(f"segment rows {a}–{b - 1}: current never reached {ONSET_A} A — no capture")
                continue
            rel = t - t[on[0]]
            lo, hi = COLDSTART_PF_WINDOW_S
            win = np.flatnonzero((rel >= lo) & (rel <= hi))
            if not len(win):
                ev.append(f"segment rows {a}–{b - 1}: no row {lo}–{hi} s after onset")
                continue
            j = a + win[np.argmin(np.abs(rel[win] - COLDSTART_PF_TARGET_S))]
            pf = float(cs["PF"].iloc[j])
            m = self.match["raw_coldstart.csv"][j]
            age = f", PF age {self.bb['PF_age_ms'].iloc[m]:.0f} ms" if ages and m >= 0 else ""
            vals.append(pf)
            ev.append(f"segment rows {a}–{b - 1}: PF {pf:.2f} at {rel[j - a]:.2f} s after onset{age}")
        if pf_app is None or not vals:
            self.checks.append(Check("Recompute: cold-start PF @5 s", "INSUFFICIENT DATA",
                                     "no app value or no capturable segment", ev))
            return
        ok = any(abs(v - pf_app) <= 0.005 for v in vals)
        self.verified |= {"tpqi.json:inputs.PF_steady_state", "summary.json:cold_start_pf_capture.pf_value"}
        self.audit_pf = pf_app if ok else vals[-1]
        ev.append("D-114 caveat: ±1 s SSR-to-current timing is unfixable in software; PF@5 s is not "
                  "defensible on pre-D-112 data.")
        self.checks.append(Check("Recompute: cold-start PF @5 s", "PASS" if ok else "FAIL",
                                 f"app {pf_app} vs audit per segment {vals}", ev))

    def check_tpqi(self) -> None:
        tj = self.js.get("tpqi.json")
        npl = self.js.get("nameplate.json", {})
        rj = self.js.get("raw_resistance.json", {})
        if not tj:
            why = ("nameplate I_rated = 0 — TPQI cannot be formed (D-106)" if not npl.get("i_rated_a")
                   else "no tpqi.json")
            self.checks.append(Check("Recompute: TPQI", "INSUFFICIENT DATA", why))
            return
        missing = [k for k, v in (("raw_resistance.json R_meas_ohm", rj.get("R_meas_ohm")),
                                  ("nameplate r_nominal_ohm", npl.get("r_nominal_ohm")),
                                  ("nameplate i_rated_a", npl.get("i_rated_a"))) if not v]
        if missing:                                   # R8: never a PASS (or a crash) on absent inputs
            self.checks.append(Check("Recompute: TPQI", "INSUFFICIENT DATA", f"missing {missing}"))
            return
        inp, ev, ok = tj.get("inputs", {}), [], True
        T = TPQI_TARGETS

        def comp(label, path, app, audit, tol=JSON_ABS_TOL):
            nonlocal ok
            good = app is not None and audit == audit and abs(app - audit) <= tol
            ok &= good
            self.verified.add(f"tpqi.json:{path}")
            ev.append(f"{label}: app {_f(app)} · audit {_f(audit)} {'✓' if good else '✗'}")
        r_ratio = rj.get("R_meas_ohm", float("nan")) / npl.get("r_nominal_ohm", float("nan"))
        i_nl = getattr(self, "audit_inl", float("nan"))
        i_ratio = i_nl / npl["i_rated_a"]
        pf = getattr(self, "audit_pf", float("nan"))
        comp("R_ratio (raw_resistance.json / nameplate)", "inputs.R_ratio", inp.get("R_ratio"), r_ratio)
        comp("I_ratio (audit I_NL / nameplate I_rated)", "inputs.I_ratio", inp.get("I_ratio"), i_ratio, 0.002)
        s = [tri(r_ratio, T["R_ratio_target"], T["R_ratio_tol"]),
             tri(i_ratio, T["I_ratio_target"], T["I_ratio_tol"]),
             tri(pf, T["PF_target"], T["PF_tol"])]
        for lbl, key, v in zip(("S_Ra", "S_Ic", "S_PF"), ("s_ra", "s_ic", "s_pf"), s):
            comp(lbl, key, tj.get(key), v, 0.05)
        tpqi = W_RA * s[0] + W_IC * s[1] + W_PF * s[2]
        comp(f"TPQI = {W_RA}·S_Ra + {W_IC}·S_Ic + {W_PF}·S_PF", "tpqi", tj.get("tpqi"), tpqi, 0.05)
        band = "LOW" if tpqi <= BAND_LOW_MAX else "MED" if tpqi <= BAND_MED_MAX else "HIGH"
        ok &= band == tj.get("band")
        ev.append(f"band: app {tj.get('band')} · audit {band} {'✓' if band == tj.get('band') else '✗'}")
        self.checks.append(Check("Recompute: TPQI", "PASS" if ok else "FAIL",
                                 f"end-to-end from raw: TPQI {tpqi:.1f} {band}", ev))

    def check_heating_waste(self) -> None:
        for kind, csvname in (("noload", "raw_noload.csv"), ("operational", "raw_operational.csv")):
            hj = self.js.get(f"heating_{kind}.json")
            df = self.pm.get(csvname)
            if hj is None or df is None:
                continue
            a, b = segments(df)[-1]          # the app writes from the last run's in-memory rows
            seg = df.iloc[a:b]
            dur = float(seg["t_s"].iloc[-1] - seg["t_s"].iloc[0])
            ev, ok = [f"last segment rows {a}–{b - 1} ({b - a} rows)"], True
            for col, n in (("T_fan", 1), ("T_shaft", 2), ("T_cable", 3)):
                dT = float(seg[col].iloc[-1] - seg[col].iloc[0])
                slope = dT / (dur / 60) if dur > 0 else float("nan")
                tag = f"t_{col[2:].lower()}" if f"dT_t_{col[2:].lower()}_c" in hj else f"t{n}"  # current / legacy keys
                for key, audit, tol in ((f"dT_{tag}_c", dT, 0.011), (f"slope_{tag}_c_per_min", slope, 0.002)):
                    app = hj.get(key)
                    good = app is not None and abs(app - audit) <= tol
                    ok &= good
                    self.verified.add(f"heating_{kind}.json:{key}")
                    ev.append(f"{key}: app {app} · audit {audit:.3f} {'✓' if good else '✗'}")
            good = abs(hj.get("duration_s", -1) - dur) <= 0.011
            ok &= good
            self.verified.add(f"heating_{kind}.json:duration_s")
            ev.append(f"duration_s: app {hj.get('duration_s')} · audit {dur:.2f} {'✓' if good else '✗'}")
            self.checks.append(Check(f"Recompute: heating_{kind}.json", "PASS" if ok else "FAIL",
                                     "ΔT = last − first row per probe, slope = ΔT / minutes", ev))
        wj = self.js.get("waste_loaded.json")
        op, nl = self.pm.get("raw_operational.csv"), self.pm.get("raw_noload.csv")
        if wj is None or op is None or "raw_operational.csv" not in self.match:
            return
        a, b = segments(op)[-1]
        tail = slice(max(a, b - 25), b)
        i, p = self.raw_I("raw_operational.csv")[tail], self.raw_P("raw_operational.csv")[tail]
        seg = op.iloc[tail]
        v, pfm = float(seg["V"].median()), float(seg["PF"].median())
        i_m, p_m = float(np.nanmedian(i)), float(np.nanmedian(p))
        t_hot = max(float(seg[c].median()) for c in ("T_fan", "T_shaft", "T_cable"))
        r_cold = wj.get("r_cold_ohm")
        r_hot = r_cold * (t_hot + COPPER_K) / (COPPER_REF_TEMP_C + COPPER_K)
        cu = i_m ** 2 * r_hot
        p_nl = None
        if nl is not None and "raw_noload.csv" in self.match:
            ps = np.sort(self.raw_P("raw_noload.csv"))
            ps = ps[~np.isnan(ps)]
            p_nl = float(ps[len(ps) // 2]) if len(ps) else None
        const = p_nl if p_nl is not None else cu
        p_in = p_m if p_m > 0 else v * i_m * pfm
        total = cu + const                                   # EQ-12, no clamp (D-142)
        ok_balance = p_in > 0 and total <= p_in
        audit = {"v_v": v, "i_a": i_m, "pf": pfm, "input_power_w": p_in, "apparent_va": v * i_m,
                 "t_hot_c": t_hot, "r_hot_ohm": r_hot, "copper_loss_w": cu, "constant_loss_w": const,
                 "total_loss_w": total,
                 "efficiency": (p_in - total) / p_in if ok_balance else None,
                 "wasted_kwh_per_year": total * ASSUMED_HOURS_PER_YEAR / 1000.0 if ok_balance else None}
        ev, ok = [f"tail {tail.stop - tail.start} rows of the last operational segment; I/P re-derived "
                  f"from black-box raw × {self.cal[3] if self.cal else '(no calibration)'}"], True
        for key, val in audit.items():
            app = wj.get(key)
            if val is None:                                  # not computable: app must say so too
                good = app is None
                shown = "not computable"
            else:
                good = app is not None and abs(app - val) <= max(abs(val) * PZEM_CLASS * 2, 0.06)
                shown = f"{val:.4g}"
            ok &= good
            self.verified.add(f"waste_loaded.json:{key}")
            ev.append(f"{key}: app {app} · audit {shown} {'✓' if good else '✗'}")
        if not ok_balance and p_in > 0 and abs(wj.get("total_loss_w", 0) - p_in) <= 0.06:
            ev.append(f"app clamped total loss to the input ({p_in:.1f} W) and stored η = "
                      f"{wj.get('efficiency')} — pre-D-142 min() clamp; the balance is impossible")
        if abs(wj.get("input_power_w", 0) - p_in) > 0.06 and abs(wj.get("input_power_w", 0) - v * i_m * pfm) <= 0.06:
            ev.append(f"app input_power_w = V·I·PF = {v * i_m * pfm:.1f} W (pre-D-41 definition), not the "
                      f"measured median P = {p_in:.1f} W")
        if nl is not None and p_nl is not None and abs(wj.get("constant_loss_w", 0) - const) > 0.06:
            p_csv = np.sort(nl["P"].dropna().to_numpy())
            alt = float(p_csv[len(p_csv) // 2]) if len(p_csv) else float("nan")
            if abs(wj.get("constant_loss_w", 0) - alt) <= 0.06:
                ev.append(f"app constant_loss_w = no-load CSV P as captured ({alt:.1f} W), not re-derived with "
                          f"the same calibration as the other outputs ({const:.1f} W) — mixed calibration")
        self.checks.append(Check("Recompute: waste_loaded.json", "PASS" if ok else "FAIL",
                                 "EQ-09 / EQ-12 chain re-derived from raw", ev))
        self.audit_waste = audit

    def check_reference(self) -> None:
        p = self.dir / "reference_readings.csv"
        if not p.exists():
            self.checks.append(Check(
                "Clamp reference readings vs PZEM", "INSUFFICIENT DATA",
                "no reference_readings.csv — nothing independent ties this motor's PZEM current to ground "
                "truth (R8: absence is not agreement)"))
            return
        hdr, rows, bad = read_rows(p)
        df = pd.DataFrame(rows, columns=hdr)
        for c in df.columns:
            if c not in ("kktc_time", "sample_kktc_time", "step", "clamp_position", "cal_unit_label",
                         "cal_refused"):
                df[c] = pd.to_numeric(df[c].replace("", np.nan), errors="coerce")
        self.checks.append(validate(REF_SCHEMA, df, "reference_readings.csv", bad))
        ev, errs, bad_n = [], [], 0
        for _, r in df.iterrows():
            line = f"{r.kktc_time} [{r.step}] clamp {r.clamp_a:.3f} A"
            if pd.isna(r.pzem_i_true):
                ev.append(line + f" · PZEM value refused/absent ({r.cal_refused or 'no sample'}) ✗")
                bad_n += 1
                continue
            raw = None
            if len(self.bb) and not pd.isna(r.millis):
                te_r = pd.Timestamp(r.sample_kktc_time).timestamp() if r.sample_kktc_time else float("nan")
                hit = self.bb[(self.bb["millis"] == r.millis) & ((self.bb["te"] - te_r).abs() < 2.0)]
                if len(hit):
                    raw = float(hit["I_raw"].iloc[0])
            indep = (r.cal_a * raw / r.cal_n_loops + r.cal_b) if raw is not None else float("nan")
            err = (r.pzem_i_true - r.clamp_a) / r.clamp_a if r.clamp_a > 0 else float("nan")
            stale = pd.isna(r.i_age_ms) or not 0 <= r.i_age_ms <= FRESH_AGE_MS
            good = abs(err) <= self.clamp_tol and not stale and (raw is None or abs(indep - r.pzem_i_true) < 1e-3)
            bad_n += not good
            errs.append(err)
            ev.append(line + f" · PZEM {r.pzem_i_true:.3f} A (age {_f(r.i_age_ms)} ms; black box → "
                      f"{_f(indep)} A) · error {err * 100:+.2f} % {'✓' if good else '✗'}")
        if errs:
            e = np.array(errs) * 100
            ev.insert(0, f"{len(errs)} comparable readings · mean error {e.mean():+.2f} % · max |error| "
                         f"{np.abs(e).max():.2f} % · tolerance ±{self.clamp_tol * 100:.1f} % (UNSOURCED, --clamp-tol-pct)")
        verdict = "INSUFFICIENT DATA" if not len(df) else "FAIL" if bad_n else "PASS"
        self.checks.append(Check("Clamp reference readings vs PZEM", verdict,
                                 f"{len(df)} readings, {bad_n} outside tolerance / stale / refused", ev))

    def check_physics(self) -> None:
        ev, bad = [], False

        def bound(label, ok, detail):
            nonlocal bad
            bad |= not ok
            ev.append(f"{'✓' if ok else '✗'} {label}: {detail}")
        tp = self.js.get("tpqi.json", {}).get("inputs", {})
        if tp.get("I_NL_A") is not None and tp.get("I_FL_A"):
            bound("I_NL ≤ I_FL", tp["I_NL_A"] <= tp["I_FL_A"], f"{tp['I_NL_A']:.3f} ≤ {tp['I_FL_A']}")
        idx = sorted({i for m in self.match.values() for i in m[m >= 0].tolist()})
        if idx:
            bb = self.bb.iloc[idx]
            live = bb[(bb["I_raw"] > 0) & (bb["V"] > 0)]
            if "I_age_ms" in bb and bb[AGES].notna().all(axis=None):
                live = live[(live[["V_age_ms", "I_age_ms", "P_age_ms"]].max(axis=1) <= FRESH_AGE_MS)]
            pf_implied = live["P"] / (live["V"] * live["I_raw"])
            viol = int((pf_implied > 1 + P_VI_TOL).sum())
            bound(f"P ≤ V·I·(1+{P_VI_TOL}) per energised row", viol == 0,
                  f"{viol} of {len(live)} rows violate (max P/(V·I) = {pf_implied.max():.3f}); a violation "
                  "means V, I and P on that row come from different instants")
            bound("PF ≤ 1 on every row", bool((bb["PF"] <= 1.0).all()), f"max PF {bb['PF'].max():.2f}")
        w = getattr(self, "audit_waste", None) or self.js.get("waste_loaded.json")
        if w:
            seg_sum = w["copper_loss_w"] + w["constant_loss_w"]
            bound("copper + constant loss ≤ input power", seg_sum <= w["input_power_w"] * (1 + PZEM_CLASS),
                  f"{w['copper_loss_w']:.1f} + {w['constant_loss_w']:.1f} = {seg_sum:.1f} W vs input "
                  f"{w['input_power_w']:.1f} W (when violated the app clamps total loss to input → η = 0)")
            bound("R_hot > R_cold", w["r_hot_ohm"] > self.js.get("waste_loaded.json", {}).get("r_cold_ohm", 0),
                  f"{w['r_hot_ohm']:.4f} Ω")
            if w.get("efficiency") is not None:
                bound("0 ≤ efficiency ≤ 1", 0 <= w["efficiency"] <= 1, f"{w['efficiency']:.3f}")
        for c in self.js.get("cycling_test.json", {}).get("cycles", []):
            if c.get("inrush_i_a") is None or c.get("steady_i_a") is None:
                continue                                  # D-143: not measurable on this rig — no bound
            bound(f"cycle {c['cycle_num']}: inrush ≥ steady current", c["inrush_i_a"] >= c["steady_i_a"],
                  f"inrush {c['inrush_i_a']} A vs steady {c['steady_i_a']} A"
                  + (" — 0.0 means NOT MEASURED stored as zero (R3)" if c["inrush_i_a"] == 0 else ""))
        pi = self.js.get("pi_test.json")
        if pi and pi.get("method") == "ir_1min_3min":     # D-177: intact check, no PI ratio
            ok = all(pi.get(k) is not None and pi[k] >= IR_MIN_MOHM for k in ("r_1min_mohm", "r_3min_mohm"))
            bound("megger band matches the readings", (pi.get("band") == "INTACT") == ok,
                  f"{pi.get('band')}: R1={pi.get('r_1min_mohm')} R3={pi.get('r_3min_mohm')} MΩ "
                  f"(min {IR_MIN_MOHM:g})")
            bound("over range stored as meter max, never 1 MΩ",
                  not any(pi.get(k + "_over_range") and pi.get(k) == 1.0 for k in ("r_1min_mohm", "r_3min_mohm")),
                  f"R1 over={pi.get('r_1min_mohm_over_range')} R3 over={pi.get('r_3min_mohm_over_range')}")
            self.verified.add("pi_test.json:pi")
        elif pi:
            over = pi.get("band") == "OVER_RANGE"
            bound("PI is a measured ratio", not over,
                  f"pi = {pi.get('pi')} stored while both readings are at meter over-range — not a "
                  "measurement (R3)" if over else f"pi = {pi.get('pi')}")
            if pi.get("r_1min_mohm") and pi.get("pi") is not None and pi.get("r_10min_mohm") is not None:
                self.verified.add("pi_test.json:pi")
                bound("PI = R10 / R1", abs(pi["pi"] - pi["r_10min_mohm"] / pi["r_1min_mohm"]) < 0.01,
                      f"{pi['r_10min_mohm']} / {pi['r_1min_mohm']}")
        self.checks.append(Check("Physics bounds", "FAIL" if bad else "PASS" if ev else "INSUFFICIENT DATA",
                                 f"{sum(e.startswith('✗') for e in ev)} of {len(ev)} bounds violated", ev))

    def check_coverage(self) -> None:
        ev, total, done = [], 0, 0
        summ = json_numbers(self.js.get("summary.json", {}))
        for sec, fname in (("tpqi", "tpqi.json"), ("pi_test", "pi_test.json"), ("cycling_test", "cycling_test.json")):
            own = json_numbers(self.js.get(fname, {}))
            for k, v in own.items():
                if f"{fname}:{k}" in self.verified and summ.get(f"{sec}.{k}") == v:
                    self.verified.add(f"summary.json:{sec}.{k}")
        for name, obj in self.js.items():
            if ".pre_" in name or name in ("nameplate.json", "raw_resistance.json", "calibration_used.json"):
                continue
            nums = json_numbers(obj)
            v = [k for k in nums if f"{name}:{k}" in self.verified]
            total += len(nums)
            done += len(v)
            if nums:
                ev.append(f"{name}: {len(v)}/{len(nums)} numbers recomputed")
        self.checks.append(Check(
            "Coverage: app numbers independently recomputed",
            "INSUFFICIENT DATA" if done < total or not total else "PASS",
            f"{done} of {total} numeric outputs recomputed from raw; the rest are NOT verified by this audit",
            ev))

    # ---- report --------------------------------------------------------
    def run(self) -> int:
        self.load()
        self.check_rows_and_time()
        self.check_ages()
        self.check_calibration()
        self.check_inl_pf()
        self.check_tpqi()
        self.check_heating_waste()
        self.check_reference()
        self.check_physics()
        self.check_coverage()
        n = Counter(c.verdict for c in self.checks)
        overall = "FAIL" if n["FAIL"] else "PASS" if not n["INSUFFICIENT DATA"] else "INCOMPLETE"
        now = datetime.now(KKTC_TZ).isoformat(timespec="seconds")
        out = [f"# Session audit — {self.dir.name}", "",
               f"Generated {now} by `scripts/session_audit.py` (D-117). Re-derives each checked number from "
               "the black-box raw log with its own code; imports only scoring constants from "
               "`app/config.py`.", "",
               f"**Overall: {overall}** — {n['PASS']} PASS · {n['FAIL']} FAIL · "
               f"{n['INSUFFICIENT DATA']} INSUFFICIENT DATA", "",
               "Black box: " + "; ".join(self.bb_notes), "",
               f"App calibration for derived outputs: {self.cal[3] if self.cal else 'none found'}", "",
               "| # | Check | Verdict | Summary |", "|---|---|---|---|"]
        out += [f"| {i} | {c.name} | **{c.verdict}** | {c.summary.replace('|', '/')} |"
                for i, c in enumerate(self.checks, 1)]
        out += ["", "## Evidence", ""]
        for i, c in enumerate(self.checks, 1):
            out += [f"### {i}. {c.name} — {c.verdict}", "", c.summary, ""] + [f"- {e}" for e in c.evidence] + [""]
        (self.dir / "AUDIT.md").write_text("\n".join(out), encoding="utf-8")
        print(f"{self.dir.name}: {overall} — {n['PASS']} PASS · {n['FAIL']} FAIL · "
              f"{n['INSUFFICIENT DATA']} INSUFFICIENT DATA → {self.dir / 'AUDIT.md'}")
        for c in self.checks:
            print(f"  [{c.verdict}] {c.name}: {c.summary}")
        return 1 if n["FAIL"] else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("motor_dir", type=Path)
    ap.add_argument("--clamp-tol-pct", type=float, default=3.0,
                    help="clamp vs PZEM agreement tolerance, %% (UNSOURCED default 3)")
    args = ap.parse_args()
    if not (args.motor_dir / "session_log.txt").exists():
        print(f"{args.motor_dir}: not a motor folder (no session_log.txt)")
        return 2
    return Audit(args.motor_dir.resolve(), args.clamp_tol_pct).run()


if __name__ == "__main__":
    sys.exit(main())
