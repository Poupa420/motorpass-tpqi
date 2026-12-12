"""D-75: logistic-regression readiness harness."""
import json
from pathlib import Path

from app.ml_readiness import readiness, build_design_matrix


def _make_motor(root: Path, mid: str, r_ratio: float, i_ratio: float,
                  pf: float, grade: int) -> None:
    d = root / "data" / mid
    d.mkdir(parents=True, exist_ok=True)
    (d / "tpqi.json").write_text(json.dumps({
        "tpqi": 70, "band": "MED",
        "inputs": {"R_ratio": r_ratio, "I_ratio": i_ratio,
                    "PF_steady_state": pf},
    }))
    (d / "expert_grade.json").write_text(json.dumps({"grade_0_100": grade}))


def test_empty_base_returns_not_ready(tmp_path):
    r = readiness(tmp_path)
    assert r.ready is False
    assert r.n_labelled == 0


def test_below_threshold_not_ready(tmp_path):
    for i in range(5):
        _make_motor(tmp_path, f"01012026#{i}", 1.0, 0.35, 0.22, 75)
    r = readiness(tmp_path)
    assert r.ready is False
    assert r.n_labelled == 5


def test_at_threshold_ready(tmp_path):
    from app.config import CLASSIFIER_MODE_AUTOFLIP_N
    for i in range(CLASSIFIER_MODE_AUTOFLIP_N):
        _make_motor(tmp_path, f"01012026#{i}", 1.0, 0.35, 0.22, 75)
    r = readiness(tmp_path)
    assert r.ready is True
    X, y, names = build_design_matrix(tmp_path)
    assert len(X) == CLASSIFIER_MODE_AUTOFLIP_N
    assert len(y) == CLASSIFIER_MODE_AUTOFLIP_N
    assert len(names) == 7
    assert all(len(row) == 7 for row in X)


def test_grade_binarised_at_60(tmp_path):
    from app.config import CLASSIFIER_MODE_AUTOFLIP_N
    for i in range(CLASSIFIER_MODE_AUTOFLIP_N):
        _make_motor(tmp_path, f"01012026#{i}", 1.0, 0.35, 0.22,
                     grade=(65 if i % 2 == 0 else 45))
    _, y, _ = build_design_matrix(tmp_path)
    assert set(y) == {0, 1}
