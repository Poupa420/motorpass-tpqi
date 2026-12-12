"""D-212: loss budget + energy + within-class ranking for every motor (one command).

    "$PY" -m scripts.energy_report [TPQI_Data root]

Reads <root>/energy_inputs.json (operator-entered, each value with its source;
created with nulls if missing — R3). Writes <motor>/loss_budget.json (a new file;
an earlier one is kept as loss_budget.pre_<stamp>.json, R7) and
<root>/reports/energy_<date>.json. No efficiency anywhere (R12).
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

from app.config import KKTC_TZ
from app.loss_budget import budget_for_folder, energy, rank_within_class
from app.thermal_attribution import compute_attribution
from app.thermal_dynamics import fit_probe, thermal_resistance
from app.triangulation import triangulate


def _jl(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def thermal_block(m: Path) -> dict:
    """D-213: exp fit per probe on the uncoupled operational run; R_th = ΔT∞ / P_in."""
    import csv
    import math
    try:
        rows = list(csv.DictReader((m / "raw_operational.csv").open()))
    except OSError:
        return {"status": "INSUFFICIENT DATA — no operational run"}
    p_loss = _jl(m / "operational_loss.json").get("input_power_w")
    out = {"p_loss_w": p_loss, "probes": []}
    for k in ("T_fan", "T_shaft", "T_cable"):
        pts = [(float(r["t_s"]), float(r[k])) for r in rows
               if r.get(k) not in (None, "", "nan") and math.isfinite(float(r[k])) and -20 < float(r[k]) < 200]
        if len(pts) < 5:
            out["probes"].append({"probe": k, "r_th_k_per_w": None, "refused_reason": "too few valid readings"})
            continue
        t, T = zip(*pts)
        out["probes"].append(thermal_resistance(fit_probe(k, np.array(t), np.array(T)), p_loss))
    ok = [p for p in out["probes"] if p.get("r_th_k_per_w") is not None]
    out["status"] = "OK" if ok else ("INSUFFICIENT DATA — every probe refused (run shorter than one "
                                     "thermal time constant); a ≥ 30 min uncoupled run is needed")
    out["iec_context"] = ("IEC 60034-1 Class F rise limit 105 K is for RATED LOAD by resistance (secondary: "
                          "Nidec TN11) — a no-load housing ΔT is context, not a pass/fail.")
    return out


def theta_mech(m: Path):
    h = _jl(m / "heating_operational.json")
    d = [h.get(f"dT_t_{k}_c") for k in ("fan", "shaft", "cable")]
    if any(x is None for x in d):
        return None
    return round(compute_attribution(*d).theta_mech, 2)

TEMPLATE = {
    "hours_per_year": 1050,
    "hours_source": "D-14 duty-cycle assumption (3 h/day × 350 d) — UNSOURCED; replace with the customer's answer",
    "tariff_tl_per_kwh": 12.092,
    "tariff_source": ("KIB-TEK 02 konut tarifesi, 251–500 kWh band (the marginal band of a household above "
                      "250 kWh/month), 'Tarife Ücretleri 1 Haziran 2026'dan itibaren', "
                      "https://www.kibtek.com/wp-content/uploads/Tarifeler/28072026.pdf — opened 2026-11-18"),
    "tl_per_usd": None, "fx_source": "", "fx_date": "",
    "shop_rewinds_per_year": None, "rewinds_source": "",
}


def main(root: Path) -> int:
    inp_p = root / "energy_inputs.json"
    if not inp_p.exists():
        inp_p.write_text(json.dumps(TEMPLATE, indent=2, ensure_ascii=False))
    inp = json.loads(inp_p.read_text())
    stamp = datetime.now(KKTC_TZ)
    motors = sorted(p for p in (root / "data").glob("*/") if (p / "nameplate.json").exists())
    budgets = {m.name: budget_for_folder(m) for m in motors}
    # D-212: rank + excess on the R-free MEASURED anchor (total no-load P_in): the same
    # quantity for every motor, no topology rule, no assumed temperature. A difference of
    # two lower bounds would be neither a bound nor like-for-like.
    ranks = rank_within_class([(k, b.p_rated_kw, b.anchor_p_in_w) for k, b in budgets.items()])
    tri_in = {}
    for m in motors:
        b = budgets[m.name]
        tri_in[m.name] = {"kw": b.p_rated_kw, "p_fw_w": b.p_fw_w, "theta_mech_k": theta_mech(m),
                          "coast_s": _jl(m / "coastdown.json").get("coast_s_median")}
    tri = triangulate(tri_in)
    rows = []
    for m in motors:
        b = budgets[m.name]
        e = energy(b.lower_bound_w, hours_per_year=inp.get("hours_per_year"),
                   hours_source=inp.get("hours_source", ""),
                   tariff_tl_per_kwh=inp.get("tariff_tl_per_kwh"), tariff_source=inp.get("tariff_source", ""),
                   tl_per_usd=inp.get("tl_per_usd"), fx_source=inp.get("fx_source", ""))
        rk = ranks.get(m.name, {})
        pen = rk.get("excess_over_class_best_w")
        pen_e = energy(pen, hours_per_year=inp.get("hours_per_year"), hours_source=inp.get("hours_source", ""),
                       tariff_tl_per_kwh=inp.get("tariff_tl_per_kwh"),
                       tariff_source=inp.get("tariff_source", ""), tl_per_usd=inp.get("tl_per_usd"))
        n_rw = inp.get("shop_rewinds_per_year")
        shop = ({"kwh_per_year": round(pen_e["kwh_per_year"] * n_rw, 1),
                 "tl_per_year": None if pen_e["tl_per_year"] is None else round(pen_e["tl_per_year"] * n_rw, 1),
                 "rewinds_per_year": n_rw, "source": inp.get("rewinds_source", "")}
                if (n_rw and pen_e["kwh_per_year"] is not None) else
                {"status": "INSUFFICIENT DATA — needs a class peer and the shop's yearly rewind count"})
        out = {"generated": stamp.isoformat(timespec="seconds"), "budget": b.as_dict(), "energy": e,
               "ranking": rk, "excess_over_class_best_energy": pen_e, "shop_scale": shop,
               "thermal": thermal_block(m), "triangulation": {**tri[m.name], "inputs": tri_in[m.name]},
               "statement": ("LOWER BOUND on wasted POWER (W); energy = W × the customer's own hours. Not an efficiency "
                             "(R12). The excess over the class-best motor is NOT attributed to the rewind.")}
        p = m / "loss_budget.json"
        if p.exists():
            old = _jl(p); old.pop("generated", None)
            if old != json.loads(json.dumps({k: v for k, v in out.items() if k != "generated"})):
                p.rename(m / f"loss_budget.pre_{stamp.strftime('%Y%m%d_%H%M%S')}.json")   # R7
        p.write_text(json.dumps(out, indent=2, ensure_ascii=False))
        rows.append(out)
        print(f"{m.name:<12} {b.p_rated_kw} kW  anchor P_in {b.anchor_p_in_w} W  strict {b.rotational_strict_w} W  "
              f"+Cu {'yes' if b.p_cu1_in_bound else 'no '} {b.p_cu1_estimate_w} W  → bound {b.lower_bound_w} W "
              f"({b.lower_bound_w_per_kw} W/kW)  kWh/yr {e['kwh_per_year']}  TL/yr {e['tl_per_year']}  "
              f"rank {rk.get('rank')}/{rk.get('class_n')} excess {pen}  {b.meter_phase_check[:60]}")
    from app.field_ops import comparisons
    comps = comparisons(root)                     # D-227: before/after and twin lines, automatic
    for c in comps:
        print(c.get("line") or f"{c['what']}: {c['status']}")
    rep = root / "reports" / f"energy_{stamp.date()}.json"
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(json.dumps({"inputs": inp, "motors": rows, "comparisons": comps}, indent=2, ensure_ascii=False))
    print(f"\nwritten: {rep}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "Desktop/TPQI_Data"))
