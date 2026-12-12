"""D-213 thermal resistance; D-214 triangulation."""
import numpy as np

from app.thermal_dynamics import _exp_model, fit_probe, thermal_resistance
from app.triangulation import triangulate


def test_r_th_from_a_converged_fit_and_refusal_on_short_window():
    t = np.linspace(0, 1500, 120)
    f = fit_probe("T_cable", t, _exp_model(t, 25.0, 40.0, 300.0))
    r = thermal_resistance(f, 200.0)
    assert abs(r["r_th_k_per_w"] - 0.2) < 0.01 and r["refused_reason"] is None
    ts = np.linspace(0, 100, 30)
    fs = fit_probe("T_cable", ts, _exp_model(ts, 25.0, 40.0, 300.0))
    assert thermal_resistance(fs, 200.0)["r_th_k_per_w"] is None
    assert thermal_resistance(f, None)["refused_reason"].startswith("INSUFFICIENT")
    cool = fit_probe("T_fan", t, _exp_model(t, 35.0, -5.0, 60.0))
    assert "did not heat" in thermal_resistance(cool, 200.0)["refused_reason"]


def test_triangulation_flags_two_of_three_and_refuses_thin_classes():
    rows = {"a": {"kw": 1.5, "p_fw_w": 30, "theta_mech_k": 4.0, "coast_s": 2.0},
            "b": {"kw": 1.5, "p_fw_w": 20, "theta_mech_k": 1.0, "coast_s": 4.0},
            "c": {"kw": 0.74, "p_fw_w": 10, "theta_mech_k": 1.0, "coast_s": 3.0}}
    t = triangulate(rows)
    assert t["a"]["verdict"].startswith("MECHANICAL-LOSS SUSPECT")
    assert t["b"]["verdict"].startswith("no agreement")
    assert t["c"]["verdict"].startswith("INSUFFICIENT DATA")


def test_coast_at_resolution_is_missing():
    rows = {"a": {"kw": 1.5, "p_fw_w": None, "theta_mech_k": 4.0, "coast_s": 0.5},
            "b": {"kw": 1.5, "p_fw_w": None, "theta_mech_k": 1.0, "coast_s": 0.5}}
    assert triangulate(rows)["a"]["verdict"].startswith("INSUFFICIENT DATA")
