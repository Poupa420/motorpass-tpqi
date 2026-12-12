"""D-216: validation-bundle panels G–L for the energy-loss attribution.

Unlike A–F (re-derived from raw files), these panels PRESENT the app's own
energy outputs (`loss_budget.json`, `noload_sweep.json`, `coastdown.json`,
`seeded_fault.json`, `tpqi_v2.json`) so every figure in the endorsement brief
traces to bundle.json. The G fit is re-done here with numpy (an independent
OLS) as a check on app.noload_sweep.
  G  sweep fit + residuals          H  loss budget + thermal closure status
  I  mechanical triangulation       J  seeded-fault check
  K  repeatability / u(P_cfw)       L  Spearman: specific loss vs blind expert grade
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

DPI = 110
GRADE = {"HIGH": 3, "MED": 2, "LOW": 1}


def _j(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def panel_sweep(motors: list[Path], out: Path) -> dict:
    rows = []
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    for m in motors:
        d = _j(m / "noload_sweep.json")
        pts, sep = d.get("points") or [], d.get("separation") or {}
        if len(pts) < 2 or not d.get("r_cold_ohm"):
            continue
        t0 = d.get("r_cold_temp_c") or 20.0
        v = np.array([p["v"] for p in pts]); i = np.array([p["i"] for p in pts]); pw = np.array([p["p"] for p in pts])
        t = np.array([p["t_housing_c"] for p in pts])
        r = d["r_cold_ohm"] * (234.5 + t) / (234.5 + t0)
        y = pw - i * i * r
        ax[0].plot(v * v, y, "o", label=m.name)
        low = v <= 0.7 * 230.0
        if low.sum() >= 4:
            k, b = np.polyfit(v[low] ** 2, y[low], 1)
            xx = np.linspace(0, (v.max()) ** 2, 50)
            ax[0].plot(xx, k * xx + b, "-")
            ax[1].plot(v[low], y[low] - (k * v[low] ** 2 + b), "o-", label=m.name)
            rows.append({"motor": m.name, "n_points": int(len(v)), "numpy_intercept_w": round(float(b), 2),
                         "app_p_fw_w": sep.get("p_fw_w"), "app_status": sep.get("p_fw_status"),
                         "headline_lower_bound_w": sep.get("headline_lower_bound_w")})
    if not rows:
        plt.close(fig)
        return {"state": "NOT MEASURED", "why": "no variac sweep recorded yet — workshop day (WORKSHOP_DAY_FINAL §2)"}
    ax[0].set_xlabel("V² (V²)"); ax[0].set_ylabel("P_in − I²R(T) (W)"); ax[0].legend(fontsize=7)
    ax[0].set_title("no-load rotational loss vs V² (IEEE 114 §7.3.3)")
    ax[1].axhline(0, color="k", lw=0.6); ax[1].set_xlabel("V (V)"); ax[1].set_ylabel("residual (W)")
    fig.tight_layout(); fig.savefig(out / "G_sweep.png", dpi=DPI); plt.close(fig)
    return {"state": "INFO", "why": "sweep fit re-done with numpy; compare with the app's P_fw", "rows": rows,
            "png": "G_sweep.png"}


def panel_budget(motors: list[Path], out: Path) -> dict:
    rows = []
    for m in motors:
        d = _j(m / "loss_budget.json")
        b = d.get("budget") or {}
        if not b:
            continue
        rows.append({"motor": m.name, "kW": b.get("p_rated_kw"), "source": b.get("source"),
                     "anchor_P_in_W": b.get("anchor_p_in_w"), "best_estimate_W": b.get("rotational_best_w"),
                     "strict_rotational_W": b.get("rotational_strict_w"),
                     "P_cu1_estimate_W": b.get("p_cu1_estimate_w"), "P_cu1_added": b.get("p_cu1_in_bound"),
                     "LOWER_BOUND_W": b.get("lower_bound_w"), "lower_bound_W_per_kW": b.get("lower_bound_w_per_kw"),
                     "kWh_per_year": (d.get("energy") or {}).get("kwh_per_year"),
                     "TL_per_year": (d.get("energy") or {}).get("tl_per_year"),
                     "hours_source": (d.get("energy") or {}).get("hours_source"),
                     "rank_in_class": (d.get("ranking") or {}).get("rank"),
                     "class_n": (d.get("ranking") or {}).get("class_n"),
                     "excess_over_class_best_W": (d.get("ranking") or {}).get("excess_over_class_best_w"),
                     "kWh_per_1000_running_h": ((d.get("energy") or {}).get("per_1000_running_hours") or {}).get("kwh"),
                     "TL_per_1000_running_h": ((d.get("energy") or {}).get("per_1000_running_hours") or {}).get("tl"),
                     "meter_phase_check": b.get("meter_phase_check"),
                     "thermal": (d.get("thermal") or {}).get("status")})
    if not rows:
        return {"state": "NOT MEASURED", "why": "run scripts/energy_report.py first"}
    fig, ax = plt.subplots(figsize=(9, 4))
    x = np.arange(len(rows)); w = 0.2
    for k, (key, lab) in enumerate((("anchor_P_in_W", "total no-load P_in (measured, no R)"),
                                    ("best_estimate_W", "rotational, best estimate"),
                                    ("strict_rotational_W", "rotational, strict"),
                                    ("LOWER_BOUND_W", "LOWER BOUND = strict rotational (D-219)"))):
        ax.bar(x + (k - 1.5) * w, [r[key] or 0 for r in rows], w, label=lab)
    ax.set_xticks(x, [r["motor"] for r in rows]); ax.set_ylabel("W"); ax.legend(fontsize=7)
    ax.set_title("loss budget per motor — every bar a measured value or a stated lower bound")
    fig.tight_layout(); fig.savefig(out / "H_budget.png", dpi=DPI); plt.close(fig)
    thermal_ok = any(r["thermal"] == "OK" for r in rows)
    return {"state": "INFO", "why": ("electrical budget per motor; thermal closure "
                                      + ("available" if thermal_ok else "INSUFFICIENT DATA on every motor (runs < 1 τ)")),
            "rows": rows, "png": "H_budget.png"}


def panel_triangulation(motors: list[Path]) -> dict:
    rows = [{"motor": m.name, **((_j(m / "loss_budget.json").get("triangulation")) or {})} for m in motors]
    rows = [r for r in rows if r.get("verdict")]
    if not rows:
        return {"state": "NOT MEASURED", "why": "run scripts/energy_report.py first"}
    flagged = [r for r in rows if r["verdict"].startswith("MECHANICAL")]
    return {"state": "INFO", "why": (f"{len(flagged)} motor(s) flagged; "
                                      f"{sum(r['verdict'].startswith('INSUFFICIENT') for r in rows)} INSUFFICIENT DATA"),
            "rows": rows}


def panel_seeded(motors: list[Path]) -> dict:
    rows = [{"motor": m.name, **_j(m / "seeded_fault.json")} for m in motors if (m / "seeded_fault.json").exists()]
    if not rows:
        return {"state": "NOT MEASURED", "why": "no seeded-fault run yet — workshop day (WORKSHOP_DAY_FINAL §2)"}
    ok = all(r.get("verdict", "").startswith("PASS") for r in rows)
    return {"state": "PASS" if ok else "FAIL", "why": "; ".join(f"{r['motor']}: {r.get('verdict')}" for r in rows),
            "rows": rows}


def panel_u(motors: list[Path]) -> dict:
    rows = []
    for m in motors:
        meas = (_j(m / "tpqi_v2.json").get("measured")) or {}
        rows.append({"motor": m.name, "p_cfw_w": meas.get("p_cfw_w"), "u_p_cfw_w": meas.get("u_p_cfw_w")})
    return {"state": "INFO", "why": ("u(P_cfw) = max(GUM u, half the spread over no-load / operational / "
                                      "cycling tails) — D-212; panel E gives the run-by-run values"), "rows": rows}


def panel_spearman(motors: list[Path], out: Path) -> dict:
    from scipy.stats import spearmanr
    pairs = []
    for m in motors:
        g = (_j(m / "expert_grade.json").get("grade") or "").upper()
        b = (_j(m / "loss_budget.json").get("budget")) or {}
        if g in GRADE and b.get("anchor_p_in_w") and b.get("p_rated_kw"):
            pairs.append((m.name, b["anchor_p_in_w"] / b["p_rated_kw"], GRADE[g], g))
    n = len(pairs)
    if n < 3:
        return {"state": "INSUFFICIENT DATA", "why": f"n = {n} graded motors with a loss figure (need ≥ 3)"}
    rho = float(spearmanr([p[1] for p in pairs], [p[2] for p in pairs]).statistic)
    fig, ax = plt.subplots(figsize=(5, 3.5))
    ax.plot([p[2] for p in pairs], [p[1] for p in pairs], "o")
    for p in pairs:
        ax.annotate(p[0], (p[2], p[1]), fontsize=7)
    ax.set_xticks([1, 2, 3], ["LOW", "MED", "HIGH"]); ax.set_xlabel("blind expert grade (M. Ertuğrul)")
    ax.set_ylabel("total no-load P_in per rated kW (W/kW)")
    ax.set_title(f"Spearman ρ = {rho:.2f}, n = {n}")
    fig.tight_layout(); fig.savefig(out / "L_spearman.png", dpi=DPI); plt.close(fig)
    return {"state": "INFO", "why": (f"Spearman ρ = {rho:.2f} with n = {n}: expected sign negative (better grade, "
                                      "less loss). No significance is claimed at this n; ties in the grades."),
            "rho": round(rho, 3), "n": n, "rows": [{"motor": a, "W_per_kW": round(b, 1), "grade": d}
                                                   for a, b, _, d in pairs], "png": "L_spearman.png"}
