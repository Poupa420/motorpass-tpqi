"""Read-only analysis of the recorded TPQI data (D-232). One owner for the report numbers.

Raw files are only ever opened for reading. Every number carries its unit and method.
Source of truth for electrical values on 2026-10-24: the PC-read PZEM day stream
(`raw/20261024_pzem.csv`), scaled by the CT calibration `ct_20261024_155437`
(through-origin gain, n_loops = 9). Motor folders are used for nameplate, R, IR and capacitor.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import signal

ROOT = Path.home() / "Desktop/TPQI_Data"
DAY = "20261024"                     # the reference day of the fleet report
# 24 Oct 2026: motor #1's CT-calibration runs (14:40–14:53) happened before its session log opened, so the
# windows are set from the session record by hand. Any other day uses the session logs (windows()).
WINDOWS_OVERRIDE = {"20261024": {"24102026#1": ("00:00", "17:40"), "24102026#2": ("17:40", "19:00"),
                                 "24102026#3": ("19:00", "23:59")}}
MOTORS = tuple(WINDOWS_OVERRIDE[DAY])
SKIP_S = 3.0          # first frames of each run are stale / inrush (audit finding)
MIN_RUN_S = 20.0      # shorter runs are listed but not used for statistics
SAME_V_TOL = 3.0      # V: comparability tolerance for "same condition" (UNSOURCED, plan §5.4)


def _root(root: Path | None) -> Path:
    return Path(root) if root else ROOT


def jload(p: Path) -> dict:
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return {}


def day_of(m: str) -> str:
    """'24102026#3' -> '20261024'."""
    return f"{m[4:8]}{m[2:4]}{m[0:2]}"


@lru_cache(maxsize=16)
def windows(day: str, root: Path | None = None) -> dict[str, tuple[str, str]]:
    """Motor on the bench by time of day, from the session logs of that day's folders."""
    if day in WINDOWS_OVERRIDE:
        return WINDOWS_OVERRIDE[day]
    ddmmyyyy = f"{day[6:]}{day[4:6]}{day[:4]}"
    starts = []
    for f in sorted((_root(root) / "data").glob(f"{ddmmyyyy}#*")):
        log = f / "session_log.txt"
        first = log.read_text().split("]", 1)[0].lstrip("[") if log.exists() else ""
        if first:
            starts.append((pd.Timestamp(first).strftime("%H:%M"), f.name))
    starts.sort()
    return {m: (a, starts[i + 1][0] if i + 1 < len(starts) else "23:59") for i, (a, m) in enumerate(starts)}


@lru_cache(maxsize=16)
def calibration(day: str = DAY, root: Path | None = None) -> dict:
    """Latest new-generation CT calibration (pzem_a_is_raw) dated on or before `day`."""
    cands = []
    for f in sorted((_root(root) / "calibration").glob("ct_*.json")):
        c = jload(f)
        if c.get("pzem_a_is_raw") and f.stem[3:11] <= day and float(c.get("b", 0) or 0) == 0.0:
            cands.append((f.stem, f.name, c))
    if not cands:
        raise FileNotFoundError(f"no usable CT calibration on or before {day}")
    _, name, c = cands[-1]
    return {"a": float(c["a"]), "n_loops": int(c["n_loops"]), "file": name, "dated": c.get("dated")}


@lru_cache(maxsize=8)
def pzem(day: str = DAY, root: Path | None = None) -> pd.DataFrame:
    """PZEM frames with physical I and P. Range-invalid frames are dropped (counted in the inventory)."""
    c = calibration(day, root)
    p = pd.read_csv(_root(root) / "raw" / f"{day}_pzem.csv")
    p = p[(p.I_pzem < 200) & (p.PF <= 1) & (p.HZ < 70)].copy()
    p["t"] = pd.to_datetime(p.kktc_time)
    p["I"] = p.I_pzem / c["n_loops"] * c["a"]
    p["P"] = p.P / c["n_loops"] * c["a"]
    return p


@lru_cache(maxsize=8)
def slow(day: str = DAY, root: Path | None = None) -> pd.DataFrame:
    s = pd.read_csv(_root(root) / "raw" / f"{day}.csv", usecols=["kktc_time", "T_fan", "T_shaft", "T_cable"])
    s["t"] = pd.to_datetime(s.kktc_time)
    for c in ("T_fan", "T_shaft", "T_cable"):          # thermocouple glitches (e.g. 481 °C) -> NaN, never kept
        s.loc[(s[c] < -20) | (s[c] > 200), c] = np.nan
    return s


@lru_cache(maxsize=8)
def vib(day: str = DAY, root: Path | None = None) -> pd.DataFrame:
    v = pd.read_csv(_root(root) / "raw" / f"{day}_vib.csv", usecols=["kktc_time", "ax2", "ay2", "az2"]).dropna()
    v["t"] = pd.to_datetime(v.kktc_time)
    return v


def motor_of(t: pd.Timestamp, day: str = DAY, root: Path | None = None) -> str:
    hm = t.strftime("%H:%M")
    for m, (a, b) in windows(day, root).items():
        if a <= hm < b:
            return m
    return "unknown"


@lru_cache(maxsize=8)
def runs(day: str = DAY, root: Path | None = None) -> pd.DataFrame:
    """One row per energised segment: medians and robust spread over the steady part."""
    p = pzem(day, root)
    on = p[p.I > 0.3].copy()
    on["seg"] = (on.t.diff().dt.total_seconds() > 3).cumsum()
    rows = []
    for _, g in on.groupby("seg"):
        t0, t1 = g.t.min(), g.t.max()
        st = g[g.t >= t0 + pd.Timedelta(seconds=SKIP_S)]
        dur = (t1 - t0).total_seconds()
        r = {"motor": motor_of(t0, day, root), "t0": t0, "t1": t1, "dur_s": round(dur, 1), "n_frames": int(len(st))}
        for c in ("V", "I", "P", "PF"):
            x = st[c]
            r[c] = float(x.median()) if len(x) else np.nan
            r[f"{c}_sd"] = float(1.4826 * (x - x.median()).abs().median()) if len(x) > 4 else np.nan
        r["V_span"] = float(st.V.max() - st.V.min()) if len(st) else np.nan
        # A variac sweep shows up as one long segment with a large V span: flagged, not pooled.
        r["kind"] = "variac sweep" if r["V_span"] > 10 else ("short" if dur < MIN_RUN_S else "steady")
        rows.append(r)
    return pd.DataFrame(rows)


def nameplate(m: str, root: Path | None = None) -> dict:
    return jload(_root(root) / "data" / m / "nameplate.json")


# ----------------------------------------------------------------- V–I steps (any motor with a variac sweep)
def variac_steps(m: str = "24102026#1", root: Path | None = None) -> dict:
    day = day_of(m)
    st = runs(day, root)
    mine = st[st.motor == m]
    p = pzem(day, root)
    pts = []
    for sw in mine[mine.kind == "variac sweep"].itertuples():
        w = p[(p.t >= sw.t0) & (p.t <= sw.t1)].copy()
        w["blk"] = (w.V.diff().abs() > 3).cumsum()
        for _, g in w.groupby("blk"):
            if len(g) < 60 or g.I.median() < 0.5:
                continue
            g = g.iloc[25:]                                # first 5 s of each plateau dropped
            pts.append({"V": float(g.V.median()), "I": float(g.I.median()), "P": float(g.P.median()),
                        "PF": float(g.PF.median()), "n": int(len(g)),
                        "source": f"variac plateau {g.t.min():%H:%M}–{g.t.max():%H:%M}"})
    if not pts:
        return {"points": [], "note": "no variac steps recorded for this motor"}
    # Steady runs at a supply voltage not already covered by a plateau add one point per voltage group.
    steady = mine[mine.kind == "steady"].sort_values("V")
    groups = (steady.V.diff().abs() > SAME_V_TOL).cumsum()
    for _, g in steady.groupby(groups):
        v = float(g.V.median())
        if all(abs(v - q["V"]) > SAME_V_TOL for q in pts):
            pts.append({"V": v, "I": float(g.I.median()), "P": float(g.P.median()), "PF": float(g.PF.median()),
                        "n": int(g.n_frames.sum()),
                        "source": f"median of {len(g)} steady runs {g.t0.min():%H:%M}–{g.t1.max():%H:%M}"})
    pts.sort(key=lambda d: d["V"])
    out: dict = {"points": pts}
    if len(pts) >= 3:
        lv, li = np.log([d["V"] for d in pts]), np.log([d["I"] for d in pts])
        coef, cov = np.polyfit(lv, li, 1, cov=True)
        out["exponent_n"] = float(coef[0])
        out["exponent_u"] = float(np.sqrt(cov[0, 0]))
        out["method"] = "least squares of ln I on ln V; u = standard error of slope (k = 1)"
    return out


# ----------------------------------------------------------------- vibration (main run per motor)
def main_run(m: str, root: Path | None = None) -> pd.Series:
    st = runs(day_of(m), root)
    st = st[(st.motor == m) & (st.kind == "steady")]
    return st.sort_values("dur_s").iloc[-1]


def vib_run(m: str, root: Path | None = None) -> dict:
    r = main_run(m, root)
    v = vib(day_of(m), root)
    w = v[(v.t >= r.t0 + pd.Timedelta(seconds=SKIP_S)) & (v.t <= r.t1 - pd.Timedelta(seconds=1))]
    dur = (w.t.max() - w.t.min()).total_seconds()
    fs = len(w) / dur
    a = w[["ax2", "ay2", "az2"]].to_numpy()
    a = a - a.mean(0)
    env = w.set_index("t")[["ax2", "ay2", "az2"]].resample("1s")
    rms = np.sqrt(env.var(ddof=0).sum(axis=1)).where(env.size() > 0.5 * fs) * 1000
    f, pxx = signal.welch(a, fs=fs, nperseg=512, axis=0)
    pxx = pxx.sum(1)
    em_f = abs(100 - fs)                                   # 100 Hz magnetic line folded by sampling at fs
    # Same band as the 2 Dec audit (em_band_analysis.py): folded line + first sideband.
    band = (f >= max(em_f - 1.0, 0.2)) & (f <= em_f + 1.6)
    em_share = float(pxx[band].sum() / pxx[f > 0.2].sum())
    return {"fs_hz": float(fs), "n": int(len(w)), "env_t_s": (rms.index - rms.index[0]).total_seconds().to_numpy(),
            "env_mg": rms.to_numpy(), "rms_mg": float(np.nanmedian(rms)),
            "rms_mg_sd": float(1.4826 * np.nanmedian(np.abs(rms - np.nanmedian(rms)))),
            "f_hz": f, "psd": pxx, "em_folded_hz": float(em_f), "em_share": em_share,
            "t0": r.t0, "t1": r.t1}


def temps_run(m: str, root: Path | None = None) -> dict:
    r = main_run(m, root)
    s = slow(day_of(m), root)
    w = s[(s.t >= r.t0) & (s.t <= r.t1)].set_index("t")[["T_fan", "T_shaft", "T_cable"]].resample("2s").median()
    t_s = (w.index - w.index[0]).total_seconds().to_numpy()
    rise = {c: float(w[c].dropna().iloc[-5:].median() - w[c].dropna().iloc[:5].median()) for c in w if w[c].notna().sum() > 10}
    return {"t_s": t_s, "T": w, "rise_K": rise, "dur_s": float(r.dur_s)}


# ----------------------------------------------------------------- data quality timeline
def quality_timeline(day: str = DAY, root: Path | None = None, bin_s: int = 10) -> pd.DataFrame:
    """Per-bin availability (0–1) of each stream against its nominal rate."""
    rule = f"{bin_s}s"
    raw = pd.read_csv(_root(root) / "raw" / f"{day}_pzem.csv", usecols=["kktc_time", "I_pzem", "PF", "HZ"])
    raw["t"] = pd.to_datetime(raw.kktc_time)
    raw["ok"] = (raw.I_pzem < 200) & (raw.PF <= 1) & (raw.HZ < 70)
    q = pd.DataFrame({"pzem": raw.set_index("t").ok.resample(rule).sum() / (5 * bin_s)})
    s = slow(day, root).set_index("t")[["T_fan", "T_shaft", "T_cable"]]
    q["temperature"] = s.notna().all(axis=1).resample(rule).sum() / (5 * bin_s)
    v = vib(day, root).set_index("t")
    moving = (v[["ax2", "ay2", "az2"]].diff().abs().sum(axis=1) > 0)   # frozen MPU repeats the same word
    q["vibration"] = moving.resample(rule).sum() / (99 * bin_s)
    on = pzem(day, root).set_index("t").I.resample(rule).max()
    q["motor_on"] = (on > 0.3).reindex(q.index).fillna(False)
    return q.clip(upper=1.0)


# ----------------------------------------------------------------- features (shared with the identity cards)
@dataclass
class Feature:
    value: float | None
    u: float | None
    unit: str
    method: str
    note: str = ""

    def as_dict(self) -> dict:
        d = {"value": None if self.value is None or not np.isfinite(self.value) else round(float(self.value), 4),
             "u": None if self.u is None or not np.isfinite(self.u) else round(float(self.u), 4),
             "unit": self.unit, "method": self.method}
        if self.note:
            d["note"] = self.note
        return d


def motor_features(m: str, root: Path | None = None) -> dict:
    """The fingerprint feature set of plan §5.2 for one motor session. Missing -> value None + note (R3)."""
    rd = _root(root) / "data" / m
    npl = nameplate(m, root)
    st = runs(day_of(m), root)
    mine = st[(st.motor == m) & (st.kind == "steady")]
    ref_v = float(main_run(m, root).V)
    same = mine[(mine.V - ref_v).abs() <= SAME_V_TOL]
    f: dict[str, Feature] = {}

    def pooled(c: str) -> Feature:
        x = same[c]
        u = float(x.std(ddof=1)) if len(x) > 1 else float("nan")
        unit = {"V": "V", "I": "A", "P": "W", "PF": "1"}[c]
        return Feature(float(x.median()), u, unit, f"median of {len(x)} steady runs at {ref_v:.1f} ± {SAME_V_TOL:g} V; "
                       "u = SD between runs (same day only)")
    f["mains_v"] = pooled("V")
    f["p_in_w"] = pooled("P")
    f["i_a"] = pooled("I")
    f["pf"] = pooled("PF")
    f["pf"].note = "meter PF resolution 0.01"
    i_n = npl.get("i_rated_a")
    f["i_over_in"] = Feature(f["i_a"].value / i_n if i_n else None, f["i_a"].u / i_n if i_n else None, "1",
                             "I / nameplate I_N", "" if i_n else "no nameplate current")
    rr = jload(rd / "raw_resistance.json")
    f["r_cold_ohm"] = Feature(rr.get("R_meas_ohm"), 0.1 if rr.get("R_meas_ohm") else None, "ohm",
                              "two-wire multimeter, as read (not referred to 20 °C)",
                              "single reading; u = meter resolution")
    pi = jload(rd / "pi_test.json")
    ir = pi.get("r_1min_mohm")
    f["ir_1min_mohm"] = Feature(ir, None, "MΩ", f"megger {pi.get('test_voltage_v', '?')} V, 1 min",
                                "at or above meter range" if pi.get("r_1min_over_range") else "")
    f["run_cap_uf"] = Feature(npl.get("run_cap_uf_measured"), None, "µF", "multimeter, out of circuit",
                              f"nameplate {npl.get('run_cap_uf_nameplate')} µF")
    v = vib_run(m, root)
    f["vib_rms_mg"] = Feature(v["rms_mg"], v["rms_mg_sd"], "mg",
                              "median 1-s RMS of ax+ay+az (acceleration), bolted, DE pad",
                              "acceleration, NOT velocity; depends on mounting and pad position")
    f["vib_em_share"] = Feature(v["em_share"], None, "1", f"Welch power from −1.0 to +1.6 Hz around the folded 100 Hz line "
                                f"({v['em_folded_hz']:.2f} Hz) / total above 0.2 Hz (audit method)")
    t = temps_run(m, root)
    f["t_cable_rise_k"] = Feature(t["rise_K"].get("T_cable"), None, "K",
                                  f"housing probe, last 10 s − first 10 s of a {t['dur_s']:.0f} s run",
                                  "housing, not winding; run much shorter than thermal time constant")
    vs = variac_steps(m, root)
    f["sat_exponent"] = Feature(vs.get("exponent_n"), vs.get("exponent_u"), "1",
                                f"d ln I / d ln V over {len(vs['points'])} voltage points",
                                "" if "exponent_n" in vs else "no variac steps recorded for this motor")
    return {k: x.as_dict() for k, x in f.items()}


def repeatability(motors=MOTORS, root: Path | None = None) -> pd.DataFrame:
    """Within-motor (run-to-run) vs between-motor spread of P_in per rated kW."""
    rows = []
    for m in motors:
        st = runs(day_of(m), root)
        kw = nameplate(m, root).get("p_rated_kw")
        ref_v = float(main_run(m, root).V)
        g = st[(st.motor == m) & (st.kind == "steady") & ((st.V - ref_v).abs() <= SAME_V_TOL)]
        x = g.P / kw
        rows.append({"motor": m, "kW": kw, "V_ref": ref_v, "n_runs": len(g), "P_per_kW_median": float(x.median()),
                     "within_sd": float(x.std(ddof=1)), "cv_pct": float(100 * x.std(ddof=1) / x.mean())})
    return pd.DataFrame(rows)
