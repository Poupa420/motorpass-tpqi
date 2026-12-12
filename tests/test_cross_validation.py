"""PART I — cross-validation tests."""
from __future__ import annotations

import pytest

from app.cross_validation import (
    LOSS_RESIDUAL_TOLERANCE_FRAC,
    MIN_PAIRS_FOR_KENDALL,
    rank_correlation,
    three_way_loss,
)


# ─── three_way_loss ────────────────────────────────────────────────────────
def test_three_way_loss_balances_within_tolerance():
    # P_in 800 W, P_stator = 4²·2.5 = 40 W, P_fw = 60 W
    # residual = 800 − 40 − 60 = 700 W = 87.5% — too large → not balanced
    r = three_way_loss(800.0, 4.0, 2.5, 60.0)
    assert not r.balances_within
    assert r.p_residual_w == 700.0

def test_three_way_loss_balanced_case():
    # Choose numbers so residual is < 15 % of P_in
    # P_in = 200, P_stator = 3²·5 = 45, P_fw = 130 → residual = 25 = 12.5 %
    r = three_way_loss(200.0, 3.0, 5.0, 130.0)
    assert r.balances_within
    assert "BALANCES" in r.verdict

def test_three_way_loss_oversubtracted():
    r = three_way_loss(50.0, 5.0, 5.0, 50.0)   # P_stator 125 alone > P_in
    assert r.p_residual_w < 0
    assert "OVERSUBTRACTED" in r.verdict

def test_three_way_loss_insufficient_data():
    r = three_way_loss(0.0, 3.0, 2.0, 40.0)
    assert "INSUFFICIENT_DATA" in r.verdict

def test_loss_tolerance_constant_is_15_percent():
    assert abs(LOSS_RESIDUAL_TOLERANCE_FRAC - 0.15) < 1e-9


# ─── rank_correlation ─────────────────────────────────────────────────────
def test_rank_correlation_perfect_concordance():
    r = rank_correlation([1, 2, 3, 4, 5], [10, 20, 30, 40, 50])
    assert not r.refused
    assert r.tau is not None and abs(r.tau - 1.0) < 1e-9

def test_rank_correlation_perfect_discordance():
    r = rank_correlation([1, 2, 3, 4, 5], [50, 40, 30, 20, 10])
    assert not r.refused
    assert r.tau is not None and abs(r.tau + 1.0) < 1e-9

def test_rank_correlation_refuses_below_4_pairs():
    r = rank_correlation([1, 2, 3], [10, 20, 30])
    assert r.refused
    assert str(MIN_PAIRS_FOR_KENDALL) in r.refused_reason

def test_rank_correlation_length_mismatch_raises():
    with pytest.raises(ValueError):
        rank_correlation([1, 2, 3, 4], [1, 2, 3])


# ─── D-105: zero-variance guard (Prompt 2 §6) ────────────────────────────
def test_rank_correlation_refuses_single_band_fleet():
    """All motors sitting in one TPQI band → no rank correlation defined.
    Was returning scipy's NaN silently; must now refuse explicitly and
    cite D-19 (fleet must span multiple quality bands)."""
    r = rank_correlation([50, 50, 50, 50], [10, 20, 30, 40])
    assert r.refused is True
    assert r.tau is None and r.p_value is None
    assert "insufficient spread" in r.refused_reason.lower()
    assert "D-19" in r.refused_reason

def test_rank_correlation_refuses_constant_second_axis():
    r = rank_correlation([1, 2, 3, 4], [70, 70, 70, 70])
    assert r.refused is True
    assert "scores_b" in r.refused_reason

def test_rank_correlation_ok_when_both_axes_vary():
    r = rank_correlation([50, 60, 70, 80], [40, 50, 60, 70])
    assert r.refused is False
    assert r.tau is not None and r.tau > 0.9
