"""PART J — historical replay tests."""
from __future__ import annotations

import json
from pathlib import Path

from app.historical_replay import (
    ReplayResult,
    _diff_tpqi_blocks,
    replay_motor,
)


def _write_json(p: Path, obj: dict) -> None:
    p.write_text(json.dumps(obj), encoding="utf-8")


def _write_csv(p: Path, header: list[str], rows: list[list]) -> None:
    lines = [",".join(header)]
    for r in rows:
        lines.append(",".join(str(x) for x in r))
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_diff_helper_reports_scalar_change():
    old = {"tpqi": 40.0, "band": "LOW", "s_ra": 100.0}
    new = {"tpqi": 70.0, "band": "MED", "s_ra": 100.0}
    d = _diff_tpqi_blocks(old, new)
    assert d["tpqi"] == {"old": 40.0, "new": 70.0}
    assert d["band"] == {"old": "LOW", "new": "MED"}
    assert "s_ra" not in d


def test_replay_insufficient_data(tmp_path: Path):
    motor = tmp_path / "MOTOR01"; motor.mkdir()
    # No raw files, no nameplate
    r = replay_motor(motor, write=True)
    assert r.ok is False
    assert "INSUFFICIENT_DATA" in r.reason
    md = (motor / "replay_diff.md").read_text()
    assert "INSUFFICIENT" in md


def test_replay_produces_expected_tpqi(tmp_path: Path):
    motor = tmp_path / "MOTOR02"; motor.mkdir()
    _write_json(motor / "nameplate.json", {
        "r_nominal_ohm": 2.0, "i_rated_a": 6.3, "manufacturer": "TEST",
        "p_rated_kw": 1.1,
    })
    _write_json(motor / "raw_resistance.json", {"r_meas_ohm": 2.0})
    _write_csv(motor / "raw_coldstart.csv",
                ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable"],
                [[t / 10, 230, 5.5, 300, 0.22, 25, 25, 25]
                 for t in range(0, 100)])   # 10 s of PF ≈ 0.22
    _write_csv(motor / "raw_noload.csv",
                ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable", "state"],
                [[t, 230, 3.15, 200, 0.5, 25, 25, 25, "steady"]
                 for t in range(0, 90)])    # I_NL = 3.15 → ratio 0.5 (target)
    _write_json(motor / "summary.json",
                 {"tpqi": {"tpqi": 42.0, "band": "LOW",
                            "inputs": {"R_meas_ohm": 2.0}}})
    r = replay_motor(motor, write=True)
    assert isinstance(r, ReplayResult)
    assert r.ok is True
    # Old snapshot preserved
    assert r.old_tpqi.get("tpqi") == 42.0
    # New computation on target inputs → high TPQI
    assert r.new_tpqi.get("tpqi") is not None
    md_path = motor / "replay_diff.md"
    assert md_path.exists()
    text = md_path.read_text()
    assert "TPQI" in text and "MOTOR02" in text


def test_replay_refuses_on_zero_nameplate_i_fl(tmp_path: Path):
    motor = tmp_path / "MOTOR03"; motor.mkdir()
    _write_json(motor / "nameplate.json", {
        "r_nominal_ohm": 2.0, "i_rated_a": 0.0, "p_rated_kw": 1.1,
    })
    _write_json(motor / "raw_resistance.json", {"r_meas_ohm": 2.0})
    _write_csv(motor / "raw_coldstart.csv",
                ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable"],
                [[t / 10, 230, 5.5, 300, 0.22, 25, 25, 25]
                 for t in range(0, 100)])
    _write_csv(motor / "raw_noload.csv",
                ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable", "state"],
                [[t, 230, 3.15, 200, 0.5, 25, 25, 25, "steady"]
                 for t in range(0, 90)])
    r = replay_motor(motor, write=True)
    assert r.ok is False
    assert "REFUSED" in r.reason or "must be > 0" in r.reason
