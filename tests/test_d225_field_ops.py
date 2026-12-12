"""D-225…D-227: shop-day operations without a command line."""
import json

import pytest

from app import field_ops


def _root(tmp_path, motors=("24102026#1", "24102026#2")):
    root = tmp_path / "TPQI"
    for m in motors:
        b = root / "data" / m
        b.mkdir(parents=True)
        (b / "nameplate.json").write_text(json.dumps({"p_rated_kw": 1.5, "i_rated_a": 10.0, "v_rated_v": 230.0,
                                                      "insulation_class": "F"}))
        (b / "raw_resistance.json").write_text(json.dumps({"R_meas_ohm": 2.2, "temps_at_entry_c": {"T_fan": 25.0}}))
        (b / "inspection.json").write_text(json.dumps({"answers": {"topology": "cap_start"}}))
    (root / "calibration").mkdir(parents=True)
    return root


def _noload(root, m, p, i=8.5, v=229.0):
    for name in ("noload_loss.json", "operational_loss.json"):
        (root / "data" / m / name).write_text(json.dumps(
            {"v_v": v, "i_a": i, "pf": 0.25, "input_power_w": p, "winding_temp_c": 35.0,
             "core_friction_windage_w": p - 200, "stator_copper_w": 200.0, "r_cold_ohm": 2.2}))


def test_link_motor_and_refusals(tmp_path):
    root = _root(tmp_path)
    ok, msg = field_ops.link_motor(root, "24102026#2", "24102026#1", "after_rewind")
    assert ok and "AFTER-REWIND" in msg
    assert not field_ops.link_motor(root, "24102026#2", "24102026#1", "twin")[0]          # never overwritten
    assert not field_ops.link_motor(root, "24102026#1", "24102026#1", "retest")[0]
    assert not field_ops.link_motor(root, "24102026#1", "24102026#2", "nonsense")[0]


def test_before_after_comparison_is_automatic(tmp_path):
    root = _root(tmp_path)
    _noload(root, "24102026#1", 400.0); _noload(root, "24102026#2", 460.0)
    field_ops.link_motor(root, "24102026#2", "24102026#1", "after_rewind")
    (c,) = field_ops.comparisons(root)
    assert c["delta_p_in_w"] == 60.0 and "rewind changed losses" in c["line"] and "+60 W" in c["line"]


def test_phase_check_pass_redo_and_motor_survival(tmp_path):
    root = _root(tmp_path)
    _noload(root, "24102026#1", 414.0, i=9.0)
    good = field_ops.phase_check(root, 230.0, 1.44, 3.0, 20.0)
    assert good["verdict"].startswith("PASS") and "saved_to" in good
    (m,) = good["motors"]
    assert m["bound_after_w"] < m["bound_before_w"] and m["survives"]
    bad = field_ops.phase_check(root, 230.0, 3.0, 3.0, 20.0)                  # 3 A ≠ 1.44 A for 20 µF
    assert bad["verdict"].startswith("REDO") and "saved_to" not in bad
    huge = field_ops.phase_check(root, 230.0, 1.44, 60.0, 20.0, save=False)  # ≈ 10° → #1 drops
    assert not huge["motors"][0]["survives"]


def test_wire_plan_marks_long_wire_optional():
    hi = field_ops.wire_plan(9.0)
    lo = field_ops.wire_plan(1.92)
    assert hi["practical"] and hi["length_m"] <= 20
    assert not lo["practical"] and "SKIP" in lo["advice"]


def test_energy_inputs_never_invent_hours(tmp_path):
    root = _root(tmp_path)
    d = field_ops.save_energy_inputs(root, hours_per_day=None, months_per_year=None, hours_source="",
                                     rewinds_per_year=None, rewinds_source="", tl_per_usd=None,
                                     fx_date="", fx_source="")
    assert d["hours_per_year"] is None and "INSUFFICIENT" in d["hours_source"]
    d = field_ops.save_energy_inputs(root, hours_per_day=3, months_per_year=4, hours_source="customer",
                                     rewinds_per_year=600, rewinds_source="owner", tl_per_usd=40.0,
                                     fx_date="2026-11-20", fx_source="bank")
    assert d["hours_per_year"] == 365 and list(root.glob("energy_inputs.pre_*.json"))


def test_set_reference_refuses_untested_and_writes_v2(tmp_path):
    root = _root(tmp_path)
    assert not field_ops.set_reference(root, "24102026#2", "24102026#1", "pre_rewind_same_unit")[0]
    _noload(root, "24102026#1", 400.0); _noload(root, "24102026#2", 405.0)
    ok, msg = field_ops.set_reference(root, "24102026#2", "24102026#1", "pre_rewind_same_unit")
    assert ok and (root / "data" / "24102026#2" / "tpqi_v2.json").exists() and "TPQI v2" in msg


@pytest.mark.parametrize("cls", ["PhaseCheckDialog", "LinkMotorDialog", "ReferenceDialog",
                                 "SeededFaultDialog", "EnergyInputsDialog"])
def test_dialogs_construct_headless(qapp, tmp_path, cls):
    from app.ui import field_dialogs as fd
    root = _root(tmp_path)
    args = {"PhaseCheckDialog": (root, lambda: (230.0, 1.44, 3.0)),
            "LinkMotorDialog": (root, "24102026#2"), "ReferenceDialog": (root, "24102026#2"),
            "SeededFaultDialog": (root,), "EnergyInputsDialog": (root,)}[cls]
    d = getattr(fd, cls)(*args)
    if cls == "PhaseCheckDialog":
        d._fill(); r = d.check()
        assert r["verdict"].startswith("PASS")
