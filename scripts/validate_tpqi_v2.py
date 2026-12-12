"""D-199 evidence: independent re-derivation (NO app imports, R1) of the
quantities TPQI v2 rests on, from each motor's raw CSVs.

For every 2026-10-24+ motor:
  * per run (no-load / uncoupled operational / cycling steady tails):
    V, I, P medians, hot-winding R (IEEE 114 R(T), hottest probe median —
    a housing LOWER bound for the winding), P_cfw = P − I²·R_hot
    (IEEE 112B no-load loss segregation as described in EASA/AEMT 2003 p. 1-14)
  * reproducibility of P_cfw across the independent runs (test–retest)
  * natural-mains-variation regression of (P − I²R) on V² inside each run
    (the IEEE 112B voltage-reduction plot, over the small range the mains gives)
  * instrument uncertainty of P_cfw (PZEM ±0.5 % rectangular; CT gain from the
    clamp calibration; multimeter R ±0.5 % + 0.05 Ω)

Usage:  "$PY" scripts/validate_tpqi_v2.py [data_dir]      (prints JSON)
"""
from __future__ import annotations

import csv
import json
import math
import statistics as st
import sys
from pathlib import Path

ALPHA_CU = 234.5          # IEEE 114 / IEEE 118 copper inferred-zero temperature, °C
U_PZEM_REL = 0.005 / math.sqrt(3)     # PZEM-004T V3.0 ±0.5 % (P, I) → rectangular
U_CLAMP_REL = 0.02 / math.sqrt(3)     # clamp meter used for the CT gain, ±2 % class → rectangular


def u_r(r: float) -> float:            # DT-830 class multimeter, ±0.5 % + 0.05 Ω (as app, D-30 source)
    return 0.005 * r + 0.05


def num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def rows_of(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def r_hot(r_cold: float, t_cold: float, t_hot: float) -> float:
    return r_cold * (ALPHA_CU + t_hot) / (ALPHA_CU + t_cold)


def run_stats(rows: list[dict], r_cold: float, t_cold: float) -> dict | None:
    run = [r for r in rows if (num(r.get("I")) or 0) > 0.5 and None not in
           (num(r.get("V")), num(r.get("P")))]
    if len(run) < 10:
        return None
    probes = {}
    for k in ("T_fan", "T_shaft", "T_cable"):
        xs = [num(r.get(k)) for r in run if num(r.get(k)) is not None and -20 < num(r.get(k)) < 200]
        if xs:
            probes[k] = st.median(xs)
    t_hot = max(probes.values()) if probes else None
    if t_hot is None:
        return None
    rh = r_hot(r_cold, t_cold, t_hot)
    V = [num(r["V"]) for r in run]; I = [num(r["I"]) for r in run]; P = [num(r["P"]) for r in run]
    pcfw_i = [p - i * i * rh for p, i in zip(P, I)]
    v2 = [v * v for v in V]
    n = len(v2); mx = sum(v2) / n; my = sum(pcfw_i) / n
    sxx = sum((x - mx) ** 2 for x in v2); sxy = sum((x - mx) * (y - my) for x, y in zip(v2, pcfw_i))
    slope = sxy / sxx if sxx > 0 else None
    inter = my - slope * mx if slope is not None else None
    ss_tot = sum((y - my) ** 2 for y in pcfw_i)
    r2 = (1 - sum((y - (inter + slope * x)) ** 2 for x, y in zip(v2, pcfw_i)) / ss_tot) if slope and ss_tot > 0 else None
    Pm, Im, Vm = st.median(P), st.median(I), st.median(V)
    pcu = Im * Im * rh
    pcfw = Pm - pcu
    # GUM: P and I share the CT gain (fully correlated) → combine on the gain once
    u_p_inst = Pm * U_PZEM_REL
    u_pcu = pcu * math.sqrt((2 * U_PZEM_REL) ** 2 + (u_r(r_cold) / r_cold) ** 2)
    # CT gain g scales P by g and I²R by g²: ∂P_cfw/∂g = Pm − 2·pcu
    u_gain = abs(Pm - 2 * pcu) * U_CLAMP_REL
    u_pcfw = math.sqrt(u_p_inst ** 2 + u_pcu ** 2 + u_gain ** 2)
    return {"n": n, "V_med": round(Vm, 1), "V_range": [round(min(V), 1), round(max(V), 1)],
            "I_med": round(Im, 3), "P_med": round(Pm, 1), "t_hot_c": t_hot, "r_hot": round(rh, 4),
            "P_cu": round(pcu, 1), "P_cfw": round(pcfw, 1), "u_P_cfw": round(u_pcfw, 1),
            "P_cfw_at_230V_core_scaled": (round(pcfw + slope * (230.0 ** 2 - Vm ** 2), 1)
                                          if slope is not None and slope > 0 else None),
            "fit_V2": {"slope_W_per_V2": slope, "intercept_W": inter, "r2": r2}}


def analyse(motor: Path) -> dict:
    npl = json.loads((motor / "nameplate.json").read_text())
    rr = json.loads((motor / "raw_resistance.json").read_text())
    r_cold = float(rr["R_meas_ohm"])
    temps = [v for v in (rr.get("temps_at_entry_c") or {}).values() if isinstance(v, (int, float))]
    t_cold = st.median(temps) if temps else 20.0
    out = {"motor": motor.name, "P_N_kW": npl.get("p_rated_kw"), "I_FL_A": npl.get("i_rated_a"),
           "R_cold": r_cold, "T_cold_c": t_cold, "runs": {}}
    nl = [r for r in rows_of(motor / "raw_noload.csv") if r.get("state") == "steady"]
    out["runs"]["noload"] = run_stats(nl, r_cold, t_cold)
    op = rows_of(motor / "raw_operational.csv")
    op = op[len(op) // 10:]                                    # skip the start transient
    out["runs"]["operational"] = run_stats(op, r_cold, t_cold)
    cy = rows_of(motor / "raw_cycling.csv")
    tails = []
    for c in sorted({r["cycle"] for r in cy}):
        on = [r for r in cy if r["cycle"] == c and (num(r.get("I")) or 0) > 0.5]
        if on:
            t_end = max(num(r["t_on_s"]) for r in on)
            tails += [r for r in on if num(r["t_on_s"]) >= t_end - 10.0]
    out["runs"]["cycling_tails"] = run_stats(tails, r_cold, t_cold)
    vals = [v["P_cfw"] for v in out["runs"].values() if v]
    if len(vals) >= 2:
        m = st.mean(vals); s = st.stdev(vals)
        out["reproducibility"] = {"P_cfw_runs": vals, "mean": round(m, 1), "sd": round(s, 1),
                                  "cv_pct": round(100 * s / m, 2),
                                  "mdc95_W": round(2.77 * s, 1)}   # 1.96·√2·s (minimal detectable change)
    return out


if __name__ == "__main__":
    base = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "Desktop/TPQI_Data/data"
    res = [analyse(m) for m in sorted(base.iterdir()) if (m / "raw_noload.csv").exists()]
    print(json.dumps(res, indent=1))
