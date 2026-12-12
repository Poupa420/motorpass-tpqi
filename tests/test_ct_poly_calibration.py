"""D-48 (Session 2 #8): polynomial CT calibration extension."""
import pytest
from app.corrections import fit_clamp_poly, apply_poly_calibration


def _readings(true_a, offset_b=0.0, gain_a=1.0, n=8):
    return [{"pzem_a": a * n, "clamp_a": gain_a * a + offset_b, "n_loops": n}
             for a in true_a]


def test_linear_data_recovers_linear_coefs():
    r = _readings([5, 10, 20, 40, 80], offset_b=0.05, gain_a=1.03)
    c = fit_clamp_poly(r)
    assert len(c) == 4                       # cubic default at 5 points
    assert abs(c[0] - 0.05) < 1e-3           # intercept
    assert abs(c[1] - 1.03) < 1e-3           # linear term
    # Higher-order terms should be near-zero for linear input
    assert abs(c[2]) < 1e-3
    assert abs(c[3]) < 1e-3


def test_apply_roundtrip():
    r = _readings([5, 10, 20], offset_b=0.02, gain_a=1.05)
    c = fit_clamp_poly(r)               # degree 2 → 3 coefs
    for a in (5, 10, 20):
        assert apply_poly_calibration(a, c) == pytest.approx(1.05 * a + 0.02, abs=1e-3)


def test_too_few_points_falls_back_to_identity():
    assert fit_clamp_poly([]) == [0.0, 1.0]
    assert fit_clamp_poly([{"pzem_a": 5, "clamp_a": 5, "n_loops": 8}]) == [0.0, 1.0]


def test_degree_auto_scales():
    r2 = _readings([5, 10, 20])          # 3 points → degree 2 → 3 coefs
    assert len(fit_clamp_poly(r2)) == 3
    r5 = _readings([5, 10, 20, 40, 80])  # 5 → degree 3 → 4 coefs
    assert len(fit_clamp_poly(r5)) == 4
