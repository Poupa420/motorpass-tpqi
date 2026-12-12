"""D-211/D-212: loss budget + energy + within-class ranking (one owner)."""
import json

import pytest

from app.loss_budget import (
    budget_for_folder,
    energy,
    main_is_line_current,
    rank_within_class,
    rated_copper_estimate,
    stator_cu_w,
)


def test_stator_cu_owner_matches_ieee_r_of_t():
    assert stator_cu_w(2.0, 1.0, 20.0) == pytest.approx(4.0)
    assert stator_cu_w(2.0, 1.0, 115.0) == pytest.approx(4.0 * (234.5 + 115) / 254.5)


def test_rated_copper_uses_ieee112_table1_and_unknown_class_is_low():
    w, t, src = rated_copper_estimate(4.6, 5.1, 25.5, "F")
    assert t == 115.0 and "IEEE 112" in src and w == pytest.approx(4.6**2 * 5.1 * (234.5 + 115) / (234.5 + 25.5), abs=0.05)
    w2, t2, _ = rated_copper_estimate(4.6, 5.1, 25.5, None)
    assert t2 == 75.0 and w2 < w
    assert rated_copper_estimate(None, 5.1, 25.5, "F")[0] is None


def test_topology_rule():
    assert main_is_line_current("cap_start") is True
    assert main_is_line_current("split_phase") is True
    assert main_is_line_current("PSC") is False
    assert main_is_line_current("cap_start_cap_run") is False
    assert main_is_line_current(None) is None


def _folder(tmp_path, topo="cap_start", sweep=None):
    b = tmp_path / "m"; b.mkdir(parents=True)
    (b / "nameplate.json").write_text(json.dumps({"p_rated_kw": 0.74, "i_rated_a": 4.6, "v_rated_v": 230.0,
                                                  "insulation_class": "F"}))
    (b / "raw_resistance.json").write_text(json.dumps({"R_meas_ohm": 5.1, "temps_at_entry_c": {"T_fan": 25.5}}))
    (b / "inspection.json").write_text(json.dumps({"answers": {"topology": topo}}))
    for name, p in (("noload_loss.json", 224.0), ("operational_loss.json", 221.0)):
        (b / name).write_text(json.dumps({"v_v": 226.0, "i_a": 1.92, "input_power_w": p, "winding_temp_c": 30.0}))
    if sweep:
        (b / "noload_sweep.json").write_text(json.dumps(sweep))
    return b


def test_budget_without_sweep_takes_the_lower_run_and_never_adds_the_cu_estimate(tmp_path):
    lb = budget_for_folder(_folder(tmp_path))
    assert lb.source.startswith("direct-mains")
    assert lb.anchor_p_in_w == 221.0                       # the lower of the two runs
    # D-219: I_N and T_spec push UP → the estimate never enters the lower bound
    assert not lb.p_cu1_in_bound and lb.lower_bound_w == pytest.approx(lb.rotational_strict_w, abs=0.05)
    assert lb.p_cu1_estimate_w > 0 and "NOT part of the lower bound" in lb.p_cu1_note
    assert lb.rotor_copper_w is None and "not measurable" in lb.rotor_copper_reason
    assert lb.stray_load_w is None and lb.p_fw_status.startswith("REFUSED")


def test_budget_excludes_cu_estimate_for_cap_run(tmp_path):
    lb = budget_for_folder(_folder(tmp_path, topo="cap_start_cap_run"))
    assert not lb.p_cu1_in_bound and lb.lower_bound_w == pytest.approx(lb.rotational_strict_w, abs=0.05)
    assert lb.p_cu1_estimate_w is not None and "aux" in lb.p_cu1_note


def test_budget_prefers_the_sweep(tmp_path):
    sep = {"headline_lower_bound_w": 150.0, "p_in_top_w": 200.0, "rotational_best_w": 170.0,
           "v_top_v": 228.0, "p_fw_w": 20.0, "p_fw_status": "RESOLVED", "p_core_bf_w": 150.0,
           "r_upper_source": "x", "label": "no-load rotational loss"}
    lb = budget_for_folder(_folder(tmp_path, sweep={"separation": sep}))
    assert lb.source.startswith("variac sweep") and lb.rotational_strict_w == 150.0 and lb.p_fw_w == 20.0


def test_energy_insufficient_without_inputs():
    e = energy(100.0, hours_per_year=None, hours_source="", tariff_tl_per_kwh=12.092, tariff_source="x")
    assert e["kwh_per_year"] is None and "INSUFFICIENT DATA" in e["status"]
    e = energy(100.0, hours_per_year=1000, hours_source="survey", tariff_tl_per_kwh=12.0, tariff_source="x",
               tl_per_usd=None)
    assert e["kwh_per_year"] == 100.0 and e["tl_per_year"] == 1200.0 and e["usd_per_year"] is None


def test_rank_within_class_and_no_peer():
    r = rank_within_class([("a", 1.5, 240.0), ("b", 1.5, 470.0), ("c", 0.74, 200.0)])
    assert r["a"]["excess_over_class_best_w"] == 0.0 and r["b"]["excess_over_class_best_w"] == 230.0
    assert r["b"]["class_n"] == 2 and "NOT attributed to the rewind" in r["b"]["note"]
    assert r["c"]["excess_over_class_best_w"] is None and "no peer" in r["c"]["note"]
    assert "penalty" not in str(r)


def test_phase_check_lowers_the_bound_and_absent_check_is_disclosed(tmp_path):
    from app.meter_check import phase_error_bound
    root = tmp_path / "root"; (root / "data").mkdir(parents=True); (root / "calibration").mkdir()
    b = _folder(root / "data")
    lb0 = budget_for_folder(b)
    assert lb0.meter_phase_check.startswith("NOT DONE") and lb0.sensitivity_w_per_deg > 0
    chk = phase_error_bound(p_meas_w=2.0, v_v=230.0, i_a=1.44)       # 20 µF run cap, 2 W shown
    (root / "calibration" / "phase_check_20261120_090000.json").write_text(json.dumps(chk))
    lb1 = budget_for_folder(b)
    assert lb1.meter_phase_term_w > 0 and lb1.lower_bound_w < lb0.lower_bound_w
    assert lb1.meter_phase_check.startswith("DONE")


def test_energy_per_1000_hours_needs_no_hours_assumption():
    e = energy(150.0, hours_per_year=None, hours_source="", tariff_tl_per_kwh=12.092, tariff_source="x")
    assert e["per_1000_running_hours"] == {"kwh": 150.0, "tl": 1813.8} and e["kwh_per_year"] is None
