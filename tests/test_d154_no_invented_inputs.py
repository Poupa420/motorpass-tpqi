"""D-153/D-154: the per-motor equation-summary page evaluates equations on
this motor's recorded data only. It used a 25 °C measurement temperature,
an invented 300 turns × 0.3 m winding, an illustrative 80 °C / 6.3 A
operating point and a 0.22 PF stand-in, and printed the results as if they
were this motor's values."""
import json

from app.equation_summary_page import _eval, _load_motor_inputs


def test_r_correction_uses_the_recorded_temperature(tmp_path):
    (tmp_path / "raw_resistance.json").write_text(json.dumps(
        {"R_meas_ohm": 2.0, "source": "multimeter",
         "temps_at_entry_c": {"T_fan": 30.0, "T_shaft": 30.0, "T_cable": 29.0, "TAMB": None}}))
    lhs, _, _ = _eval(_load_motor_inputs(tmp_path), "EQ-01")
    assert "R@30.0" in lhs and "R@25" not in lhs
    # 2.0 · (234.5+20)/(234.5+30) = 1.924 Ω (IEEE copper constant)
    assert "1.924" in lhs


def test_r_correction_refused_without_a_temperature(tmp_path):
    (tmp_path / "raw_resistance.json").write_text(json.dumps({"R_meas_ohm": 2.0, "source": "manual_edit"}))
    lhs, _, note = _eval(_load_motor_inputs(tmp_path), "EQ-01")
    assert lhs == "—" and "t_r_meas_c" in note


def test_no_invented_geometry_or_operating_point(tmp_path):
    (tmp_path / "nameplate.json").write_text(json.dumps({"wire_gauge_mm": 0.8}))
    (tmp_path / "raw_resistance.json").write_text(json.dumps({"R_meas_ohm": 2.0}))
    inp = _load_motor_inputs(tmp_path)
    assert "not evaluated" in _eval(inp, "EQ-02")[0]
    assert "not evaluated" in _eval(inp, "EQ-17")[0]


def test_tpqi_rows_refuse_without_pf():
    inp = {"tpqi_inputs": {"R_meas_ohm": 2.0, "R_nominal_ohm": 2.0, "I_NL_A": 3.0, "I_FL_A": 6.0}}
    assert _eval(inp, "EQ-04")[2] == "missing input: cold-start PF"
