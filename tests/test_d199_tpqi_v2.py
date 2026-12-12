"""D-199: TPQI v2 — rewind equivalence against a motor-specific reference.

Ground truth by construction: the reference is the motor's original state,
the 'rewound' state differs by a KNOWN physical defect, and the verdict must
follow the true rewind loss increase against τ = 15 % (EASA/AEMT 2003, IEC
loss tolerance)."""
import json

import pytest

from app.tpqi_v2 import (
    Reference,
    compute_tpqi_v2,
    r_at_20c,
    reference_from_folder,
    tpqi_v2_for_folder,
)

# Motor 24102026#1 as measured (D-200-corrected no-load split): 1.5 kW, I_FL 10 A
BASE = dict(ir_1min_mohm=2000.0, n0_rpm=2970.0, p_rated_kw=1.5, i_rated_a=10.0,
            speed_rpm=2890.0, f_rated_hz=50.0, r_cold_ohm=2.2, r_cold_temp_c=20.0,
            p_cfw_w=240.0, u_p_cfw_w=3.0, v_noload_v=229.3, t_op_c=40.0)
REF = Reference(source="pre_rewind_same_unit", r20_ohm=2.2, p_cfw_w=240.0, v_v=229.3, u_p_cfw_w=3.0)


def v2(**kw):
    args = {**BASE, "reference": REF, **kw}
    return compute_tpqi_v2(**args)


def test_r20_referral_is_ieee114():                                   # EQ-39
    assert r_at_20c(2.2, 35.0) == pytest.approx(2.2 * 254.5 / 269.5)
    assert r_at_20c(2.0, 20.0) == 2.0


def test_identical_rewind_is_equivalent():
    r = v2()
    assert r.verdict == "EQUIVALENT" and abs(r.comparison["rli"]) < 1e-9


def test_thinner_wire_beyond_tolerance_is_degraded():
    # wire area −40 % → R × 1/0.6: ΔP_cu at rated ≈ 100·1.467·1.078 = 158 W, RLI ≈ 33 %
    r = v2(r_cold_ohm=2.2 / 0.6)
    assert r.verdict == "DEGRADED" and r.comparison["rli_ci95"][0] > 0.15


def test_multimeter_resolution_makes_a_25pct_area_defect_inconclusive():
    # −25 % wire area → RLI ≈ 16.6 % but DT-830 u(R) ≈ 0.06 Ω gives CI ≈ 12–21 %:
    # the honest answer is INCONCLUSIVE (validation plan: 4-wire DC resistance).
    r = v2(r_cold_ohm=2.2 / 0.75)
    assert r.verdict == "INCONCLUSIVE" and r.comparison["rli"] == pytest.approx(0.166, abs=0.005)


def test_core_damage_beyond_tolerance_is_degraded():
    r = v2(p_cfw_w=240.0 + 120.0)          # burnout core damage: +50 % no-load loss
    assert r.verdict == "DEGRADED"


def test_borderline_defect_is_inconclusive_not_guessed():
    lref = 240.0 + 100.0 * 2.2 * (234.5 + 40) / 254.5
    r = v2(p_cfw_w=240.0 + 0.15 * lref)   # true RLI exactly τ
    assert r.verdict == "INCONCLUSIVE"


def test_no_reference_is_not_assessable():
    r = v2(reference=None)
    assert r.verdict == "NOT ASSESSABLE" and "original" in " ".join(r.reasons).lower()


def test_insulation_below_5_megohm_fails():
    assert v2(ir_1min_mohm=3.0).verdict == "FAIL"


def test_speed_gate_retired_d208():
    # D-208 (R12): no speed sensor → the gate is retired, never "FAIL" or a silent pass
    r = v2(n0_rpm=1495.0)
    assert "speed" not in r.gates and r.verdict == "EQUIVALENT"
    assert any("speed gate" in x for x in r.reasons)


def test_lower_bound_lref_only_makes_rli_larger():
    with_eta = v2(reference=Reference(**{**REF.__dict__, "eta": 0.70}), p_cfw_w=270.0)
    lower = v2(p_cfw_w=270.0)
    assert lower.comparison["l_ref_w"] < with_eta.comparison["l_ref_w"]
    assert lower.comparison["rli"] > with_eta.comparison["rli"]


def test_twin_reference_carries_unit_to_unit_spread():
    twin = Reference(**{**REF.__dict__, "source": "new_same_model_unit"})
    r = v2(reference=twin)
    assert r.comparison["unit_to_unit_u"] > 0 and r.verdict == "INCONCLUSIVE"


def test_bad_reference_source_rejected():
    with pytest.raises(ValueError):
        Reference(source="lookup_table")


def _folder(tmp_path, name, r=2.2, t=20.0, cfw=240.0, ir=2000.0):
    d = tmp_path / name
    d.mkdir()
    (d / "nameplate.json").write_text(json.dumps({"p_rated_kw": 1.5, "i_rated_a": 10.0,
                                                  "speed_rpm": 2890.0, "f_rated_hz": 50.0}))
    (d / "pi_test.json").write_text(json.dumps({"r_1min_mohm": ir}))
    (d / "raw_resistance.json").write_text(json.dumps(
        {"R_meas_ohm": r, "temps_at_entry_c": {"T_fan": t, "T_shaft": t, "T_cable": t, "TAMB": None}}))
    for n, extra in (("noload_loss.json", 0.0), ("operational_loss.json", 2.0)):
        (d / n).write_text(json.dumps({"core_friction_windage_w": cfw + extra, "input_power_w": 415.0,
                                       "stator_copper_w": 175.0, "r_cold_ohm": r, "v_v": 229.3,
                                       "winding_temp_c": 40.0}))
    return d


def test_folder_pipeline_and_reference_record(tmp_path):
    before = _folder(tmp_path, "pre")
    after = _folder(tmp_path, "post", cfw=300.0)
    ref = reference_from_folder(before, "pre_rewind_same_unit")
    (after / "tpqi_reference.json").write_text(json.dumps(ref.__dict__))
    r = tpqi_v2_for_folder(after)
    assert r.measured["p_cfw_w"] == 301.0 and r.comparison["delta_p_cfw_w"] == 60.0
    assert r.verdict in ("INCONCLUSIVE", "DEGRADED")
    assert tpqi_v2_for_folder(before).verdict == "NOT ASSESSABLE"


def test_reference_cli_writes_and_keeps_previous(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("set_ref", "scripts/set_tpqi_reference.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    d = tmp_path / "m"; d.mkdir()
    assert mod.main([str(d), "--source", "oem_datasheet", "--r20", "2.1", "--p-cfw", "180"]) == 0
    assert mod.main([str(d), "--source", "oem_datasheet", "--r20", "2.0", "--p-cfw", "170"]) == 0
    assert json.loads((d / "tpqi_reference.json").read_text())["r20_ohm"] == 2.0
    assert json.loads((d / "tpqi_reference.prev.json").read_text())["r20_ohm"] == 2.1
