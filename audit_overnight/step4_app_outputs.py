"""Run one repo version's app functions on motors #1/#2 stored inputs → JSON."""
import json
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from app.cycling_test import CycleSample, compute_cycling
from app.pi_test import compute_pi
from app.power_analysis import analyse_loaded
from app.tpqi import _interpolate_lookup

out = {}
for m in ("24072026#1", "23082026#2"):
    d = Path.home() / "Desktop/TPQI_Data/data" / m
    w = json.loads((d / "waste_loaded.json").read_text())
    r = analyse_loaded(v_v=w["v_v"], i_a=w["i_a"], pf=w["pf"], r_cold_ohm=w["r_cold_ohm"],
                       p_no_load_w=w["constant_loss_w"], t_hot_c=w["t_hot_c"], p_in_w=w["input_power_w"]).as_dict()
    cy = json.loads((d / "cycling_test.json").read_text())
    keep = ("cycle_num", "inrush_i_a", "starting_pf_5s", "steady_i_a", "steady_pf", "on_duration_s", "housing_c_start", "housing_c_end")
    c = compute_cycling([CycleSample(**{k: x[k] for k in keep}) for x in cy["cycles"]]).as_dict()
    pi = json.loads((d / "pi_test.json").read_text())
    p = compute_pi(pi["r_1min_mohm"], pi["r_10min_mohm"]).as_dict()
    kw = json.loads((d / "nameplate.json").read_text())["p_rated_kw"]
    out[m] = {"waste_loaded": {k: r[k] for k in ("total_loss_w", "estimated_output_w", "efficiency", "efficiency_band", "wasted_kwh_per_year")},
              "cycling": {k: c[k] for k in ("starting_pf_drift_pct", "inrush_drift_pct", "steady_i_drift_pct", "max_drift_pct", "verdict")},
              "pi": {k: p[k] for k in ("pi", "band")},
              "r_nominal_lookup": dict(zip(("R_ohm", "u_pct", "source"), _interpolate_lookup(kw)))}
print(json.dumps(out))
