"""D-210: no-load sweep — ceiling, steps, per-point R(T), strict lower bound,
P_fw split as secondary attribution (owner's amendments 1–3)."""
import math

import pytest

from app.noload_sweep import (
    PZEM_V_MIN_V,
    SweepPoint,
    separate,
    sweep_steps,
    v_ceiling,
)
from app.power_analysis import r_hot


def test_ceiling_is_min_of_mains_and_rated_and_refuses_without_mains():
    assert v_ceiling(mains_v=[233.0, 228.4], v_rated=230.0) == (228.4, "measured mains")
    assert v_ceiling(mains_v=[236.0], v_rated=230.0) == (230.0, "nameplate V_rated")
    v, why = v_ceiling(mains_v=[], v_rated=230.0)
    assert v is None and "mains" in why


def test_steps_start_at_ceiling_never_above_and_stop_at_pzem_floor():
    s = sweep_steps(228.4)
    assert s[0] == 228.4 and max(s) == 228.4
    assert s[1] == 220.0 and s[-1] == PZEM_V_MIN_V == 80.0
    assert all(a > b for a, b in zip(s, s[1:]))


def _synthetic(p_fw=20.0, k_core=0.0015, r20=2.5, t_c=35.0, i0=0.012):
    """No-load points: I ∝ V (magnetising), P = P_fw + k·V² + I²R(T)."""
    pts = []
    for v in sweep_steps(230.0):
        i = i0 * v
        r = r_hot(r20, t_c, 20.0)
        pts.append(SweepPoint(v=v, i=i, p=p_fw + k_core * v * v + i * i * r, t_housing_c=t_c))
    return pts


def test_split_recovers_p_fw_and_headline_is_strict_lower_bound():
    pts = _synthetic()
    s = separate(pts, r_cold_ohm=2.5, r_cold_temp_c=20.0, v_rated=230.0, insulation_class="F")
    assert s.p_fw_status == "RESOLVED" and s.p_fw_w == pytest.approx(20.0, abs=0.5)
    top = pts[0]
    assert s.p_in_top_w == pytest.approx(top.p, abs=0.01)                     # R-free anchor
    assert s.rotational_best_w == pytest.approx(20.0 + 0.0015 * 230**2, abs=0.01)
    # strict uses R at 155 °C (class F ceiling) → larger I²R → smaller loss
    assert s.r_upper_ohm == pytest.approx(r_hot(2.5, 155.0, 20.0), abs=1e-4)
    assert s.rotational_strict_w < s.rotational_best_w < s.p_in_top_w
    assert s.headline_lower_bound_w < s.rotational_strict_w       # minus 2u(meter)
    assert "backward-field" in s.label


def test_measured_hot_r_replaces_class_limit():
    s = separate(_synthetic(), r_cold_ohm=2.5, r_cold_temp_c=20.0, v_rated=230.0,
                 insulation_class="F", hot_r_ohm=2.9)
    assert s.r_upper_ohm == 2.9 and "measured" in s.r_upper_source


def test_unknown_class_uses_highest_class_temperature():
    s = separate(_synthetic(), r_cold_ohm=2.5, r_cold_temp_c=20.0, v_rated=230.0, insulation_class=None)
    assert s.r_upper_ohm == pytest.approx(r_hot(2.5, 180.0, 20.0), abs=1e-4)


def test_noisy_intercept_not_resolved_but_headline_stands():
    pts = _synthetic(p_fw=0.5)
    noisy = [SweepPoint(p.v, p.i, p.p + (6.0 if k % 2 else -6.0), p.t_housing_c) for k, p in enumerate(pts)]
    s = separate(noisy, r_cold_ohm=2.5, r_cold_temp_c=20.0, v_rated=230.0, insulation_class="F")
    assert s.p_fw_status.startswith("NOT RESOLVED") and s.p_core_bf_w is None
    assert s.headline_lower_bound_w is not None and math.isfinite(s.headline_lower_bound_w)


def test_no_cold_r_refuses_everything_but_the_anchor():
    s = separate(_synthetic(), r_cold_ohm=None, r_cold_temp_c=None, v_rated=230.0, insulation_class="F")
    assert s.p_in_top_w is not None
    assert s.headline_lower_bound_w is None and "INSUFFICIENT DATA" in s.notes[0]


def test_minimum_power_cross_check_present():
    s = separate(_synthetic(), r_cold_ohm=2.5, r_cold_temp_c=20.0, v_rated=230.0, insulation_class="F")
    assert s.p_fw_min_power_w is not None and s.p_fw_min_power_w >= s.p_fw_w - 1e-6
