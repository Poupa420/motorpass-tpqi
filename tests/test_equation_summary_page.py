"""PART P — equation summary page tests."""
from __future__ import annotations

import json
from pathlib import Path

from app.equation_summary_page import render, write_equation_summary_md
from app.equation_register import verify_all


def _write_json(p: Path, obj: dict) -> None:
    p.write_text(json.dumps(obj), encoding="utf-8")


def _write_csv(p: Path, header: list[str], rows: list[list]) -> None:
    lines = [",".join(header)]
    for r in rows:
        lines.append(",".join(str(x) for x in r))
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _stub_motor(tmp_path: Path, motor_id: str = "MOTOR01") -> Path:
    motor = tmp_path / motor_id
    motor.mkdir()
    _write_json(motor / "nameplate.json", {
        "manufacturer": "TEST", "p_rated_kw": 1.1, "v_rated_v": 230.0,
        "i_rated_a": 6.3, "wire_gauge_mm": 0.7,
        "r_nominal_ohm": 2.2, "insulation_class": "F", "speed_rpm": 2800,
    })
    _write_json(motor / "raw_resistance.json", {"r_meas_ohm": 2.2})
    _write_csv(motor / "raw_coldstart.csv",
                ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable"],
                [[t / 10, 230, 5.5, 300, 0.22, 25, 25, 25]
                 for t in range(0, 100)])
    _write_csv(motor / "raw_noload.csv",
                ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable", "state"],
                [[t, 230, 3.15, 200, 0.5, 25, 25, 25, "steady"]
                 for t in range(0, 90)])
    _write_json(motor / "summary.json", {
        "tpqi": {"inputs": {"R_meas_ohm": 2.2, "R_nominal_ohm": 2.2,
                              "I_NL_A": 3.15, "I_FL_A": 6.3,
                              "PF_steady_state": 0.22}},
    })
    _write_json(motor / "pi_test.json", {
        "r_1min_mohm": 200.0, "r_10min_mohm": 800.0,
    })
    _write_json(motor / "pump_condition.json", {
        "shutoff_head_m": 22.4,
        "inputs": {"pressure_closed_bar": 2.2, "current_closed_a": 4.0},
    })
    return motor


def test_render_produces_row_per_equation(tmp_path: Path):
    motor = _stub_motor(tmp_path)
    text = render(motor)
    verifs = verify_all()
    # One data row per equation.
    for v in verifs:
        assert v.id in text, f"{v.id} missing from rendered summary"
    # Source classification appears in each row.
    assert "VERIFIED" in text
    assert "SECONDARY_SOURCE_ONLY" in text
    assert "UNSOURCED" in text


def test_render_notes_missing_input(tmp_path: Path):
    motor = tmp_path / "MOTOR_MINIMAL"; motor.mkdir()
    # Only a nameplate + resistance; no coldstart / noload → several
    # equations must emit `missing input:`.
    _write_json(motor / "nameplate.json", {
        "manufacturer": "T", "p_rated_kw": 1.1, "v_rated_v": 230.0,
        "i_rated_a": 6.3, "wire_gauge_mm": 0.5,
        "r_nominal_ohm": 2.0, "insulation_class": "F", "speed_rpm": 2800,
    })
    _write_json(motor / "raw_resistance.json", {"r_meas_ohm": 2.0})
    text = render(motor)
    assert "missing input" in text


def test_write_equation_summary_md_writes_file(tmp_path: Path):
    motor = _stub_motor(tmp_path, "M2")
    p = write_equation_summary_md(motor)
    assert p.exists()
    text = p.read_text()
    assert "M2" in text
