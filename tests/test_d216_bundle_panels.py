"""D-216: energy panels G–L work on a synthetic motor before real sweep data exists."""
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from bundle_energy_panels import panel_seeded, panel_spearman, panel_sweep  # noqa: E402

from app.noload_sweep import SweepPoint, separate, sweep_steps  # noqa: E402
from app.power_analysis import r_hot  # noqa: E402


def _motor(root: Path, name: str, p_fw: float, grade: str, anchor: float) -> Path:
    m = root / name; m.mkdir()
    pts = []
    for v in sweep_steps(230.0):
        i = 0.012 * v
        pts.append(SweepPoint(v, i, p_fw + 0.0015 * v * v + i * i * r_hot(2.5, 30.0, 20.0), 30.0))
    sep = separate(pts, r_cold_ohm=2.5, r_cold_temp_c=20.0, v_rated=230.0, insulation_class="F")
    (m / "noload_sweep.json").write_text(json.dumps({"points": [p.__dict__ for p in pts], "r_cold_ohm": 2.5,
                                                      "r_cold_temp_c": 20.0, "separation": sep.as_dict()},
                                                     default=list))
    (m / "expert_grade.json").write_text(json.dumps({"grade": grade}))
    (m / "loss_budget.json").write_text(json.dumps({"budget": {"anchor_p_in_w": anchor, "p_rated_kw": 1.5}}))
    return m


def test_sweep_panel_refits_independently(tmp_path):
    ms = [_motor(tmp_path, "a", 20.0, "HIGH", 300.0), _motor(tmp_path, "b", 35.0, "MED", 400.0),
          _motor(tmp_path, "c", 50.0, "LOW", 500.0)]
    g = panel_sweep(ms, tmp_path)
    assert g["state"] == "INFO" and (tmp_path / "G_sweep.png").exists()
    for row, true in zip(g["rows"], (20.0, 35.0, 50.0)):
        assert abs(row["numpy_intercept_w"] - true) < 1.0
        assert abs(row["numpy_intercept_w"] - row["app_p_fw_w"]) < 0.5
    sp = panel_spearman(ms, tmp_path)
    assert sp["n"] == 3 and sp["rho"] == -1.0


def test_seeded_panel_states(tmp_path):
    m = tmp_path / "s"; m.mkdir()
    assert panel_seeded([m])["state"] == "NOT MEASURED"
    (m / "seeded_fault.json").write_text(json.dumps({"verdict": "PASS — copper-loss path confirmed within 2u"}))
    assert panel_seeded([m])["state"] == "PASS"
