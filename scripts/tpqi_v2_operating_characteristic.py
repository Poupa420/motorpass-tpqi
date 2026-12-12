"""D-199 proof step: does each index detect a rewind defect of KNOWN size?

Each real 2026-10-24 motor is taken as its own "original" (its measured R, no-load
I0, P0, P_cfw, V). Rewind defects with known physics are then applied:

  * thinner wire (AR100-2025 §3.6 violation): area −a  →  R × 1/(1−a)
  * core damage at burnout (EASA/AEMT 2003): core+F&W loss + c

and each "rewound" motor and its "original" are re-measured N times with the
noise THIS RIG actually has (multimeter ±0.5 % + 0.05 Ω and its 0.1 Ω display
resolution; P_cfw run-to-run spread + PZEM ±0.5 %, from scripts/validate_tpqi_v2.py).

v2 verdict: app.tpqi_v2.compute_tpqi_v2 (reference = the noisy "original").
v1 score:   app.tpqi.compute_tpqi with R_nominal as the shop records it
            (the same multimeter reading — D-190) and with the ideal reference
            (the original R); I0 and PF follow the added in-phase loss current.

This is a resolution / operating-characteristic analysis on measured noise —
it proves what the decision rule CAN detect on this rig; it is not a substitute
for the physical seeded-fault tests in the validation plan.
Usage: "$PY" scripts/tpqi_v2_operating_characteristic.py  (prints JSON)
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import TPQI_V2_LOSS_TOLERANCE as TAU  # noqa: E402
from app.tpqi import compute_tpqi  # noqa: E402
from app.tpqi_v2 import Reference, compute_tpqi_v2  # noqa: E402

N = 400
RNG = np.random.default_rng(199)
# Measured on this rig (validate_tpqi_v2.py, D-200-corrected; T_op = op-run housing max)
MOTORS = {
    "24102026#1": dict(P_N=1.5, I_FL=10.0, R=2.2, V=229.3, I0=8.88, P0=414.2, cfw=240.5, sd_cfw=1.7, T_op=39.3),
    "24102026#2": dict(P_N=1.5, I_FL=10.0, R=2.3, V=223.4, I0=8.48, P0=644.0, cfw=474.7, sd_cfw=6.2, T_op=32.8),
    "24102026#3": dict(P_N=0.74, I_FL=4.6, R=5.1, V=226.1, I0=1.93, P0=221.0, cfw=201.1, sd_cfw=6.2, T_op=31.0),
}
AREA = [0.0, 0.10, 0.20, 0.30, 0.40]
CORE = [0.0, 0.10, 0.25, 0.50, 1.00]


def meas_r(r):            # DT-830: ±0.5 % + 0.05 Ω (1σ) then 0.1 Ω display resolution
    return round(float(RNG.normal(r, 0.005 * r + 0.05)) * 10) / 10


def meas_cfw(p, m):
    u = math.hypot(m["sd_cfw"], 0.005 / math.sqrt(3) * m["P0"])
    return float(RNG.normal(p, u)), u


def v1_score(m, r_meas, r_nom, d_cfw):
    p0 = m["P0"] + d_cfw
    i_q2 = m["I0"] ** 2 - (m["P0"] / m["V"]) ** 2
    i0 = math.sqrt(max(i_q2, 0.0) + (p0 / m["V"]) ** 2)
    pf = min(p0 / (m["V"] * i0), 1.0)
    return compute_tpqi(r_meas, r_nom, i0, m["I_FL"], round(pf, 2)).tpqi


def run(name, m):
    out = []
    k_t = (234.5 + m["T_op"]) / 254.5
    l_ref = m["cfw"] + m["I_FL"] ** 2 * m["R"] * k_t
    for a in AREA:
        for c in CORE:
            r_true = m["R"] / (1 - a)
            d_cfw = c * m["cfw"]
            rli_true = (m["I_FL"] ** 2 * (r_true - m["R"]) * k_t + d_cfw) / l_ref
            verdicts = {"EQUIVALENT": 0, "INCONCLUSIVE": 0, "DEGRADED": 0}
            v1_same, v1_ideal = [], []
            for _ in range(N):
                r_ref = meas_r(m["R"]); cfw_ref, u_ref = meas_cfw(m["cfw"], m)
                r_new = meas_r(r_true); cfw_new, u_new = meas_cfw(m["cfw"] + d_cfw, m)
                ref = Reference("pre_rewind_same_unit", r20_ohm=r_ref, p_cfw_w=cfw_ref, v_v=m["V"],
                                u_p_cfw_w=u_ref)
                res = compute_tpqi_v2(ir_1min_mohm=2000.0, n0_rpm=None, p_rated_kw=m["P_N"],
                                      i_rated_a=m["I_FL"], speed_rpm=None, f_rated_hz=None,
                                      r_cold_ohm=r_new, r_cold_temp_c=20.0, p_cfw_w=cfw_new,
                                      u_p_cfw_w=u_new, v_noload_v=m["V"], t_op_c=m["T_op"],
                                      reference=ref)
                verdicts[res.verdict] += 1
                v1_same.append(v1_score(m, r_new, r_new, d_cfw))       # shop practice (D-190)
                v1_ideal.append(v1_score(m, r_new, r_ref, d_cfw))      # ideal independent R_nominal
            out.append({"area_cut": a, "core_up": c, "rli_true": round(rli_true, 3),
                        "truth": "DEGRADED" if rli_true > TAU else "EQUIVALENT",
                        "v2_pct": {k: round(100 * v / N, 1) for k, v in verdicts.items()},
                        "v1_same_reading_mean": round(float(np.mean(v1_same)), 1),
                        "v1_ideal_ref_mean": round(float(np.mean(v1_ideal)), 1)})
    return out


if __name__ == "__main__":
    res = {n: run(n, m) for n, m in MOTORS.items()}
    summary = {}
    for n, rows in res.items():
        deg = [r for r in rows if r["rli_true"] > TAU + 0.05]
        ok = [r for r in rows if r["rli_true"] < TAU - 0.05]
        summary[n] = {
            "v2_detects_degraded_pct": round(float(np.mean([r["v2_pct"]["DEGRADED"] for r in deg])), 1),
            "v2_false_degraded_on_equivalent_pct": round(float(np.mean([r["v2_pct"]["DEGRADED"] for r in ok])), 2),
            "v2_equivalent_on_equivalent_pct": round(float(np.mean([r["v2_pct"]["EQUIVALENT"] for r in ok])), 1),
            "v1_same_reading_score_range": [min(r["v1_same_reading_mean"] for r in rows),
                                            max(r["v1_same_reading_mean"] for r in rows)],
            "v1_ideal_ref_score_range": [min(r["v1_ideal_ref_mean"] for r in rows),
                                         max(r["v1_ideal_ref_mean"] for r in rows)],
        }
    print(json.dumps({"tau": TAU, "n_per_cell": N, "summary": summary, "cells": res}, indent=1))
