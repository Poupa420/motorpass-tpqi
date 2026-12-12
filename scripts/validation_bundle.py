"""D-204: one command → every validation chart the defense needs, from the raw
files only (R1: re-derived outside the app's own code path; the app is imported
for CONSTANTS only — kernel targets, weights, the D-32 lookup table).

Panels (each one says PASS / INFO / NOT MEASURED — never a number for a thing
that was not measured, R3):
  A  PZEM vs clamp meter           calibration/ct_*.json clamp readings
  B  Winding-R cross-check         multimeter R_meas vs the D-32 class band;
                                   4-wire DC: NOT MEASURED (no equipment)
  C  3-thermocouple agreement      raw/<day>.csv before the first energise
  D  Vibration baseline            raw/<day>_vib.csv: motor-off noise floor vs motor-on
  E  Repeatability vs fleet spread P_cfw per independent run per motor (within)
                                   vs between motors — the method is not noise
                                   only if within << between
  F  TPQI v1 (legacy) re-derived   kernels + Monte-Carlo CI rebuilt here from the
                                   stored inputs and the documented u-models,
                                   compared with tpqi.json (court condition)
  G–L energy-loss attribution      D-216, scripts/bundle_energy_panels.py — these
                                   PRESENT the app's energy outputs (loss_budget.json …)

Usage:  MPLBACKEND=Agg "$PY" scripts/validation_bundle.py [data_root] [--out DIR] [--day YYYYMMDD]
Writes PNGs, bundle.json and index.html into
<data_root>/reports/validation_bundle_<today>/ (or --out).
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import math
import statistics as st
import sys
from datetime import datetime
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from bundle_energy_panels import (  # noqa: E402  D-216 energy panels G–L
    panel_budget,
    panel_seeded,
    panel_spearman,
    panel_sweep,
    panel_triangulation,
    panel_u,
)
from validate_tpqi_v2 import analyse as analyse_losses  # noqa: E402  (no app imports)

from app.config import (  # noqa: E402  constants
    BAND_LOW_MAX,
    BAND_MED_MAX,
    KKTC_TZ,
    TPQI_TARGETS,
    W_IC,
    W_PF,
    W_RA,
)
from app.tpqi import SP_R_NOMINAL_LOOKUP  # noqa: E402  constants (data table)

DPI = 110


def num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def rows_of(p: Path) -> list[dict]:
    with p.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def jload(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# ── A. PZEM vs clamp ─────────────────────────────────────────────────────────
def panel_pzem_vs_clamp(root: Path, out: Path) -> dict:
    pts, seen = [], set()
    for f in sorted((root / "calibration").glob("ct_*.json")):
        c = jload(f)
        if not c.get("unit_label"):
            continue                                   # pre-D-116 (old unit) — not this rig
        n = c.get("n_loops") or 1
        for r in c.get("clamp_readings", []):
            pz, cl = num(r.get("pzem_a")), num(r.get("clamp_a"))
            if pz is None or cl is None:
                continue
            key = (r.get("kktc_time"), pz, cl)          # D-206: one reading saved in two files counts once
            if key in seen:
                continue
            seen.add(key)
            per_turn = pz / n if c.get("pzem_a_is_raw") else pz
            pts.append({"file": f.name, "clamp_a": cl, "pzem_per_turn_a": per_turn,
                        "a": c.get("a"), "b": c.get("b"), "dated": c.get("dated")})
    if len(pts) < 2:
        return {"state": "NOT MEASURED", "why": "fewer than 2 clamp reference points for this PZEM unit"}
    x = np.array([p["clamp_a"] for p in pts]); y = np.array([p["pzem_per_turn_a"] for p in pts])
    slope, inter = np.polyfit(x, y, 1)
    resid_pct = 100 * (y - (slope * x + inter)) / x
    fig, ax = plt.subplots(1, 2, figsize=(10, 4))
    ax[0].plot(x, y, "o", label="readings"); xx = np.linspace(0, x.max() * 1.05, 10)
    ax[0].plot(xx, slope * xx + inter, "-", label=f"fit y = {slope:.4f}·x + {inter:.3f}")
    ax[0].plot(xx, xx, "--", color="grey", label="1:1"); ax[0].set_xlabel("clamp meter (A)")
    ax[0].set_ylabel("PZEM per CT turn (A)"); ax[0].legend(); ax[0].set_title("A. PZEM vs clamp")
    ax[1].bar(range(len(pts)), resid_pct); ax[1].axhline(0, color="k", lw=0.5)
    ax[1].set_ylabel("residual (% of clamp)"); ax[1].set_xlabel("reading #"); ax[1].set_title("fit residuals")
    fig.tight_layout(); fig.savefig(out / "A_pzem_vs_clamp.png", dpi=DPI); plt.close(fig)
    worst = float(np.max(np.abs(resid_pct)))
    return {"state": "PASS" if worst <= 2.0 else "INFO", "n_points": len(pts), "slope": round(float(slope), 4),
            "intercept_a": round(float(inter), 4), "worst_residual_pct": round(worst, 2),
            "criterion": "≤ 2 % residual (clamp meter class ±2 %; the PZEM-004T V3.0 manual gives ±0.5 %)",
            "points": pts, "png": "A_pzem_vs_clamp.png"}


# ── B. Winding resistance cross-check ────────────────────────────────────────
def lookup_band(p_kw: float) -> tuple[float, float, float, str]:
    """(R, low, high, source) from the D-32 table — piecewise-linear, as documented."""
    tab = SP_R_NOMINAL_LOOKUP
    for p, r, u, s in tab:
        if abs(p - p_kw) < 1e-9:
            return r, r * (1 - u / 100), r * (1 + u / 100), s
    if p_kw <= tab[0][0] or p_kw >= tab[-1][0]:
        p, r, u, s = tab[0] if p_kw <= tab[0][0] else tab[-1]
        u += 10.0
        return r, r * (1 - u / 100), r * (1 + u / 100), s + " (endpoint, widened)"
    for (p0, r0, u0, s0), (p1, r1, u1, s1) in zip(tab, tab[1:]):
        if p0 <= p_kw <= p1:
            f = (p_kw - p0) / (p1 - p0); r = r0 + f * (r1 - r0); u = u0 + f * (u1 - u0)
            return r, r * (1 - u / 100), r * (1 + u / 100), f"interpolated {p0}–{p1} kW"
    raise ValueError(p_kw)


def panel_resistance(motors: list[Path], out: Path) -> dict:
    rows = []
    for m in motors:
        rr, npl = jload(m / "raw_resistance.json"), jload(m / "nameplate.json")
        r, p = num(rr.get("R_meas_ohm")), num(npl.get("p_rated_kw"))
        if r is None or p is None:
            continue
        lr, lo, hi, src = lookup_band(p)
        rows.append({"motor": m.name, "P_kW": p, "R_meas_ohm": r, "winding": rr.get("winding", "unknown"),
                     "lookup_ohm": round(lr, 3), "lookup_band": [round(lo, 3), round(hi, 3)], "source": src,
                     "inside_band": lo <= r <= hi, "u_multimeter_ohm": round(0.005 * r + 0.05, 3)})
    fig, ax = plt.subplots(figsize=(7, 4))
    for i, w in enumerate(rows):
        ax.errorbar(i, w["R_meas_ohm"], yerr=w["u_multimeter_ohm"], fmt="o", color="C0", capsize=4,
                    label="multimeter R_meas ± u" if i == 0 else None)
        ax.fill_between([i - 0.3, i + 0.3], w["lookup_band"][0], w["lookup_band"][1], alpha=0.25, color="C1",
                        label="D-32 class band" if i == 0 else None)
        ax.plot([i - 0.3, i + 0.3], [w["lookup_ohm"]] * 2, color="C1")
    ax.set_xticks(range(len(rows))); ax.set_xticklabels([f'{w["motor"]}\n{w["P_kW"]} kW' for w in rows])
    ax.set_ylabel("Ω"); ax.set_title("B. Winding R: multimeter vs class band — 4-wire DC: NOT MEASURED")
    ax.legend(); fig.tight_layout(); fig.savefig(out / "B_resistance_crosscheck.png", dpi=DPI); plt.close(fig)
    return {"state": "NOT MEASURED", "why": "4-wire DC resistance (battery + shunt or milliohm meter) is not on the "
            "equipment list (freeze 2026-11-14). Only the operator's multimeter reading exists; shown against "
            "the D-32 class band (a sanity check, not a reference: makers differ by ≈ 30 %).",
            "rows": rows, "png": "B_resistance_crosscheck.png"}


# ── C. Three-thermocouple agreement ──────────────────────────────────────────
def panel_thermocouples(root: Path, day: str, out: Path) -> dict:
    p = root / "raw" / f"{day}.csv"
    if not p.exists():
        return {"state": "NOT MEASURED", "why": f"{p.name} not found"}
    rows = rows_of(p)
    first = next((i for i, r in enumerate(rows) if (num(r.get("I_pzem")) or 0) > 0.5), len(rows))
    rest = rows[:first]
    t = {k: [num(r.get(k)) for r in rest] for k in ("T_fan", "T_shaft", "T_cable")}
    ok = [i for i in range(len(rest)) if all(t[k][i] is not None and -20 < t[k][i] < 200 for k in t)]
    if len(ok) < 10:
        return {"state": "NOT MEASURED", "why": "fewer than 10 at-rest rows with all three probes valid"}
    spreads = [max(t[k][i] for k in t) - min(t[k][i] for k in t) for i in ok]
    med = {k: st.median([t[k][i] for i in ok]) for k in t}
    amb = jload(root / "raw" / f"{day}_ambient.json")
    fig, ax = plt.subplots(figsize=(9, 4))
    xs = np.arange(len(ok)) / 5.0 / 60.0
    for k in t:
        ax.plot(xs, [t[k][i] for i in ok], lw=0.8, label=k)
    ax.set_xlabel("minutes before the first energise"); ax.set_ylabel("°C")
    ax.set_title(f"C. MAX6675 probes at rest ({day}) — max spread {max(spreads):.2f} °C, median {st.median(spreads):.2f} °C")
    ax.legend(); fig.tight_layout(); fig.savefig(out / "C_thermocouple_agreement.png", dpi=DPI); plt.close(fig)
    worst = max(spreads)
    return {"state": "PASS" if worst <= 2.25 else "INFO", "n_rows": len(ok), "minutes_at_rest": round(len(ok) / 300, 1),
            "probe_medians_c": {k: round(v, 2) for k, v in med.items()}, "max_spread_c": round(worst, 2),
            "median_spread_c": round(st.median(spreads), 2),
            "criterion": "≤ 2.25 °C (MAX6675 resolution 0.25 °C; K-type class-2 tolerance ±2.5 °C, IEC 60584-1 — SECONDARY_SOURCE)",
            "day_ambient_json": amb or None, "png": "C_thermocouple_agreement.png"}


# ── D. Vibration baseline ────────────────────────────────────────────────────
def panel_vibration(root: Path, day: str, out: Path) -> dict:
    pv, pd = root / "raw" / f"{day}_vib.csv", root / "raw" / f"{day}.csv"
    if not (pv.exists() and pd.exists()):
        return {"state": "NOT MEASURED", "why": "day vibration or slow file missing"}
    cur: dict[str, float] = {}
    for r in rows_of(pd):
        i = num(r.get("I_pzem"))
        if i is not None:
            k = r["kktc_time"][:19]; cur[k] = max(cur.get(k, 0.0), i)
    acc: dict[str, list[float]] = {}
    with pv.open(newline="", encoding="utf-8") as fh:
        rd = csv.reader(fh); next(rd)
        for row in rd:
            try:
                mag = math.sqrt(float(row[5]) ** 2 + float(row[6]) ** 2 + float(row[7]) ** 2)
            except (ValueError, IndexError):
                continue
            if math.isfinite(mag):
                acc.setdefault(row[0][:19], []).append(mag)
    secs = sorted(acc)
    rms = {s: float(np.std(acc[s])) for s in secs if len(acc[s]) >= 50}    # DC removed (EQ-25)
    # a frozen MPU repeats one value (D-176): std ≪ 1 LSB (1/16384 g = 0.061 mg) is not a measurement
    rms = {s: v for s, v in rms.items() if v > 0.01e-3}
    off = [rms[s] for s in rms if cur.get(s, 0.0) < 0.5]
    on = [rms[s] for s in rms if cur.get(s, 0.0) >= 0.5]
    if len(off) < 30 or len(on) < 30:
        return {"state": "NOT MEASURED", "why": "not enough motor-off or motor-on seconds"}
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    xs = np.arange(len(rms)) / 60.0
    ax[0].plot(xs, [rms[s] * 1000 for s in rms], lw=0.5)
    ax[0].set_xlabel("minutes"); ax[0].set_ylabel("per-second RMS accel (mg)"); ax[0].set_yscale("log")
    ax[0].set_title(f"D. MPU6050 per-second RMS over {day}")
    ax[1].hist([v * 1000 for v in off], bins=60, alpha=0.6, label=f"motor OFF (n={len(off)} s)")
    ax[1].hist([v * 1000 for v in on], bins=60, alpha=0.6, label=f"motor ON (n={len(on)} s)")
    ax[1].set_xscale("log"); ax[1].set_xlabel("RMS accel (mg)"); ax[1].legend(); ax[1].set_title("noise floor vs running")
    fig.tight_layout(); fig.savefig(out / "D_vibration_baseline.png", dpi=DPI); plt.close(fig)
    floor = float(np.percentile(off, 95)); run_med = float(np.median(on))
    return {"state": "PASS" if run_med > 3 * floor else "INFO",
            "noise_floor_p95_mg": round(floor * 1000, 2), "motor_off_median_mg": round(float(np.median(off)) * 1000, 2),
            "motor_on_median_mg": round(run_med * 1000, 2), "ratio_on_median_to_off_p95": round(run_med / floor, 1),
            "criterion": "running RMS > 3 × the motor-off 95th percentile (otherwise the sensor cannot see the motor)",
            "n_off_s": len(off), "n_on_s": len(on), "png": "D_vibration_baseline.png"}


# ── E. Repeatability vs between-motor spread ─────────────────────────────────
def panel_repeatability(motors: list[Path], out: Path) -> dict:
    res = []
    for m in motors:
        if (m / "raw_noload.csv").exists():
            a = analyse_losses(m)
            runs = {k: v["P_cfw"] for k, v in a["runs"].items() if v}
            if runs:
                res.append({"motor": m.name, "P_kW": a["P_N_kW"], "runs_W": runs,
                            "specific_W_per_kW": {k: v / a["P_N_kW"] for k, v in runs.items()}})
    if not res:
        return {"state": "NOT MEASURED", "why": "no motor with raw_noload.csv"}
    within_sd = [st.stdev(list(r["runs_W"].values())) for r in res if len(r["runs_W"]) >= 2]
    means = [st.mean(r["runs_W"].values()) for r in res]
    spec_means = [st.mean(r["specific_W_per_kW"].values()) for r in res]
    pooled_within = math.sqrt(sum(s * s for s in within_sd) / len(within_sd)) if within_sd else None
    within_spec = [st.stdev(r["specific_W_per_kW"].values()) for r in res if len(r["runs_W"]) >= 2]
    pooled_within_spec = math.sqrt(sum(s * s for s in within_spec) / len(within_spec)) if within_spec else None
    for r in res:                                   # D-206: CV and max–min, both stated, per motor
        v = list(r["runs_W"].values()); m = st.mean(v)
        r["cv_pct"] = round(100 * st.stdev(v) / m, 2) if len(v) >= 2 else None
        r["max_min_pct_of_mean"] = round(100 * (max(v) - min(v)) / m, 2) if len(v) >= 2 else None
    between_sd = st.stdev(means) if len(means) >= 2 else None
    between_spec_sd = st.stdev(spec_means) if len(spec_means) >= 2 else None
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    for i, r in enumerate(res):
        ys = list(r["runs_W"].values())
        ax[0].plot([i] * len(ys), ys, "o", color="C0"); ax[0].plot([i - 0.2, i + 0.2], [st.mean(ys)] * 2, color="C1")
        for k, y in r["runs_W"].items():
            ax[0].annotate(k, (i, y), fontsize=7, xytext=(4, 0), textcoords="offset points")
    ax[0].set_xticks(range(len(res))); ax[0].set_xticklabels([r["motor"] for r in res])
    ax[0].set_ylabel("P_cfw = P_in − I²R_hot (W)")
    ax[0].set_title(f"E. within-motor runs (pooled SD {pooled_within:.1f} W) vs between-motor SD {between_sd:.1f} W")
    ax[1].bar(range(len(res)), spec_means, yerr=[st.stdev(r["specific_W_per_kW"].values()) if len(r["runs_W"]) >= 2 else 0 for r in res],
              capsize=4)
    ax[1].set_xticks(range(len(res))); ax[1].set_xticklabels([r["motor"] for r in res]); ax[1].set_ylabel("W per rated kW")
    ax[1].set_title("specific no-load loss — fleet ranking (R4)")
    fig.tight_layout(); fig.savefig(out / "E_repeatability_vs_fleet.png", dpi=DPI); plt.close(fig)
    ratio = (between_sd / pooled_within) if (pooled_within and between_sd) else None
    ratio_spec = (between_spec_sd / pooled_within_spec) if (pooled_within_spec and between_spec_sd) else None
    return {"state": ("PASS" if ratio_spec > 3 else "INFO") if ratio_spec else "NOT MEASURED",
            "motors": res, "pooled_within_sd_W": round(pooled_within, 1) if pooled_within else None,
            "between_motor_sd_W": round(between_sd, 1) if between_sd else None,
            "between_motor_sd_W_per_kW": round(between_spec_sd, 1) if between_spec_sd else None,
            "between_over_within": round(ratio, 1) if ratio else None,
            "pooled_within_sd_W_per_kW": round(pooled_within_spec, 1) if pooled_within_spec else None,
            "between_over_within_W_per_kW": (round(between_spec_sd / pooled_within_spec, 1)
                                             if pooled_within_spec and between_spec_sd else None),
            "criterion": "between-motor SD > 3 × pooled within-motor SD, in W/kW (the ranking's unit) (else the ranking is noise)",
            "caveat": "the runs on one motor are from the same day and share ONE cold-R reading, so the "
                      "within-motor SD excludes the resistance error (two-wire 0.1 Ω, no 4-wire check); "
                      "the 3-day repeat with a fresh R reading (TPQI_VALIDATION §7 week 2) is still to be done",
            "png": "E_repeatability_vs_fleet.png"}


# ── F. TPQI v1 legacy re-derived (kernel + MC) ───────────────────────────────
def tri(actual, target, tol):
    d = abs(actual - target)
    if d <= tol:
        return 100.0
    if d >= 3 * tol:
        return 0.0
    return max(0.0, min(100.0, 100.0 * (1.0 - (d - tol) / (2 * tol))))


def v1(rm, rn, i_nl, i_fl, pf):
    T = TPQI_TARGETS
    s_ra = tri(rm / rn, T["R_ratio_target"], T["R_ratio_tol"])
    s_ic = tri(i_nl / i_fl, T["I_ratio_target"], T["I_ratio_tol"])
    s_pf = tri(pf, T["PF_target"], T["PF_tol"])
    return s_ra, s_ic, s_pf, W_RA * s_ra + W_IC * s_ic + W_PF * s_pf


def band(v):
    return "LOW" if v <= BAND_LOW_MAX else ("MED" if v <= BAND_MED_MAX else "HIGH")


def mc_ci(rm, rn, i_nl, i_fl, pf, same: bool, n=20000, seed=42):
    """The documented u-models (app/uncertainty.py docstrings, D-160 USB ages, D-198 draw rule)."""
    u_rm = 0.005 * rm + 0.05
    u_rn = 0.40 * rn / math.sqrt(3)
    age = 0.75
    u_i = lambda i: math.sqrt((0.005 * i + 0.001) ** 2 + (0.0318 * age / math.sqrt(3)) ** 2)   # noqa: E731
    u_pf = math.sqrt((0.01 * pf + 0.01) ** 2 + (0.00286 * age / math.sqrt(3)) ** 2)
    rng = np.random.default_rng(seed=seed)
    out = np.empty(n)
    for k in range(n):
        a = float(rng.normal(rm, u_rm)); b = max(float(rng.normal(rn, u_rn)), 0.01)
        if same:
            b = a
        c = max(float(rng.normal(i_nl, u_i(i_nl))), 0.0); d = max(float(rng.normal(i_fl, u_i(i_fl))), 0.01)
        e = min(max(float(rng.normal(pf, u_pf)), 0.0), 1.0)
        out[k] = round(v1(a, b, c, d, e)[3], 1)
    return float(np.percentile(out, 2.5)), float(np.percentile(out, 97.5)), float(np.std(out, ddof=1))


def panel_v1_rederived(motors: list[Path], out: Path) -> dict:
    rows = []
    for m in motors:
        t = jload(m / "tpqi.json")
        i = t.get("inputs") or {}
        if not all(k in i for k in ("R_meas_ohm", "R_nominal_ohm", "I_NL_A", "I_FL_A", "PF_steady_state")):
            continue
        same = abs(i["R_meas_ohm"] - i["R_nominal_ohm"]) <= 1e-9
        s_ra, s_ic, s_pf, tq = v1(i["R_meas_ohm"], i["R_nominal_ohm"], i["I_NL_A"], i["I_FL_A"], i["PF_steady_state"])
        lo, hi, sd = mc_ci(i["R_meas_ohm"], i["R_nominal_ohm"], i["I_NL_A"], i["I_FL_A"], i["PF_steady_state"], same)
        mc = (t.get("uncertainty") or {}).get("monte_carlo") or {}
        row = {"motor": m.name, "inputs": i, "rederived": {"s_ra": round(s_ra, 1), "s_ic": round(s_ic, 1),
               "s_pf": round(s_pf, 1), "tpqi": round(tq, 1), "band": band(tq), "ci95": [round(lo, 1), round(hi, 1)],
               "u_1sigma": round(sd, 2)},
               "stored": {"s_ra": t.get("s_ra"), "s_ic": t.get("s_ic"), "s_pf": t.get("s_pf"), "tpqi": t.get("tpqi"),
                          "band": t.get("band"), "ci95": [mc.get("tpqi_ci95_low"), mc.get("tpqi_ci95_high")],
                          "u_1sigma": mc.get("u_tpqi_1sigma")}}
        row["match"] = (row["rederived"]["s_ra"] == row["stored"]["s_ra"] and row["rederived"]["s_ic"] == row["stored"]["s_ic"]
                        and row["rederived"]["s_pf"] == row["stored"]["s_pf"] and row["rederived"]["tpqi"] == row["stored"]["tpqi"]
                        and row["rederived"]["ci95"] == row["stored"]["ci95"])
        row["kernel_breakpoints"] = {k: {"100 at |Δ| ≤": TPQI_TARGETS[k + "_tol"], "0 at |Δ| ≥": 3 * TPQI_TARGETS[k + "_tol"],
                                         "target": TPQI_TARGETS[k + "_target"]} for k in ("R_ratio", "I_ratio", "PF")}
        rows.append(row)
    if not rows:
        return {"state": "NOT MEASURED", "why": "no tpqi.json with inputs"}
    fig, ax = plt.subplots(figsize=(8, 4))
    for k, r in enumerate(rows):
        ax.errorbar(k - 0.1, r["stored"]["tpqi"], yerr=[[r["stored"]["tpqi"] - r["stored"]["ci95"][0]], [r["stored"]["ci95"][1] - r["stored"]["tpqi"]]],
                    fmt="s", capsize=5, label="stored tpqi.json" if k == 0 else None)
        ax.errorbar(k + 0.1, r["rederived"]["tpqi"], yerr=[[r["rederived"]["tpqi"] - r["rederived"]["ci95"][0]], [r["rederived"]["ci95"][1] - r["rederived"]["tpqi"]]],
                    fmt="o", capsize=5, label="re-derived here" if k == 0 else None)
    for y, lab in ((BAND_LOW_MAX, "LOW|MED"), (BAND_MED_MAX, "MED|HIGH")):
        ax.axhline(y, ls="--", color="grey", lw=0.7); ax.text(len(rows) - 0.5, y + 1, lab, fontsize=8, color="grey")
    ax.set_xticks(range(len(rows))); ax.set_xticklabels([r["motor"] for r in rows]); ax.set_ylabel("TPQI v1 (LEGACY)")
    ax.set_title("F. v1 point + 95 % MC CI: stored vs independent re-derivation"); ax.legend()
    fig.tight_layout(); fig.savefig(out / "F_v1_rederived.png", dpi=DPI); plt.close(fig)
    return {"state": "PASS" if all(r["match"] for r in rows) else "INFO", "rows": rows,
            "criterion": "sub-scores, TPQI and the 95 % MC interval re-derived from the stored inputs equal tpqi.json",
            "note": "v1 is LEGACY (D-199): this proves the arithmetic, not the index", "png": "F_v1_rederived.png"}


# ── report ───────────────────────────────────────────────────────────────────
def write_html(out: Path, bundle: dict) -> Path:
    css = "body{font-family:sans-serif;max-width:1100px;margin:auto;padding:16px}table{border-collapse:collapse}" \
          "td,th{border:1px solid #999;padding:3px 8px;font-size:13px}.PASS{color:#060}.INFO{color:#840}" \
          ".NOTMEASURED{color:#a00}img{max-width:100%}pre{white-space:pre-wrap;font-size:12px;background:#f4f4f4;padding:8px}"
    h = [f"<!doctype html><html><head><meta charset='utf-8'><title>TPQI validation bundle {bundle['date']}</title>"
         f"<style>{css}</style></head><body><h1>TPQI validation bundle — {bundle['date']}</h1>",
         f"<p>Data root: <code>{html.escape(str(bundle['data_root']))}</code>. Day file: {bundle['day']}. "
         "Every panel is re-derived from raw files by <code>scripts/validation_bundle.py</code> (R1); "
         "a panel marked NOT MEASURED has no number because nothing was measured (R3).</p>",
         "<table><tr><th>Panel</th><th>State</th><th>Headline</th></tr>"]
    for key, p in bundle["panels"].items():
        stt = p.get("state", "?")
        head = p.get("why") or p.get("criterion") or ""
        h.append(f"<tr><td>{html.escape(key)}</td><td class='{stt.replace(' ', '')}'>{html.escape(stt)}</td>"
                 f"<td>{html.escape(head)}</td></tr>")
    h.append("</table>")
    for key, p in bundle["panels"].items():
        h.append(f"<h2>{html.escape(key)} — <span class='{p.get('state', '').replace(' ', '')}'>{html.escape(p.get('state', ''))}</span></h2>")
        if p.get("png"):
            h.append(f"<img src='{p['png']}' alt='{html.escape(key)}'>")
        slim = {k: v for k, v in p.items() if k not in ("png", "points", "rows", "motors", "day_ambient_json")}
        h.append(f"<pre>{html.escape(json.dumps(slim, indent=1, ensure_ascii=False))}</pre>")
        if p.get("rows"):
            h.append(f"<pre>{html.escape(json.dumps(p['rows'], indent=1, ensure_ascii=False, default=str))}</pre>")
    h.append("</body></html>")
    (out / "index.html").write_text("\n".join(h), encoding="utf-8")
    return out / "index.html"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("data_root", nargs="?", default=str(Path.home() / "Desktop/TPQI_Data"))
    ap.add_argument("--out"); ap.add_argument("--day", default="20261024")
    ns = ap.parse_args(argv)
    root = Path(ns.data_root).expanduser().resolve()
    today = datetime.now(KKTC_TZ).date().isoformat()      # D-153
    out = Path(ns.out).expanduser().resolve() if ns.out else root / "reports" / f"validation_bundle_{today}"
    out.mkdir(parents=True, exist_ok=True)
    motors = sorted(p for p in (root / "data").iterdir() if p.is_dir() and (p / "nameplate.json").exists())
    bundle = {"date": today, "data_root": str(root), "day": ns.day, "motors": [m.name for m in motors], "panels": {}}
    bundle["panels"]["A PZEM vs clamp"] = panel_pzem_vs_clamp(root, out)
    bundle["panels"]["B winding R cross-check"] = panel_resistance(motors, out)
    bundle["panels"]["C 3-TC agreement"] = panel_thermocouples(root, ns.day, out)
    bundle["panels"]["D vibration baseline"] = panel_vibration(root, ns.day, out)
    bundle["panels"]["E repeatability vs fleet"] = panel_repeatability(motors, out)
    bundle["panels"]["F v1 legacy re-derived"] = panel_v1_rederived(motors, out)
    bundle["panels"]["G sweep fit + residuals"] = panel_sweep(motors, out)
    bundle["panels"]["H loss budget + thermal closure"] = panel_budget(motors, out)
    bundle["panels"]["I mechanical triangulation"] = panel_triangulation(motors)
    bundle["panels"]["J seeded-fault check"] = panel_seeded(motors)
    bundle["panels"]["K repeatability / u(P_cfw)"] = panel_u(motors)
    bundle["panels"]["L Spearman vs blind expert grade"] = panel_spearman(motors, out)
    (out / "bundle.json").write_text(json.dumps(bundle, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    idx = write_html(out, bundle)
    for k, p in bundle["panels"].items():
        print(f"{p.get('state', '?'):13s} {k}: {p.get('why') or p.get('criterion', '')}")
    print(idx)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
