"""PART I — cross-validation module.

Two independent cross-validations for the scoring pipeline:

1. Three-way electrical loss decomposition (EQ-24). Given the PART H
   no-load sweep intercept P_fw (friction + windage + core lumped),
   the stator resistive loss I²·R_hot at the operating point, and
   the measured electrical input P_in, compute the residual and
   report whether it plausibly represents the backward-field rotor
   loss expected for a single-phase capacitor motor (Veinott ch 5-6).

2. Kendall τ-b rank correlation (EQ-29) between two independent
   fleet rankings — e.g., TPQI vs pump-hydraulic Sub-B efficiency
   ranking, or TPQI vs expert-panel ranking. Reports τ, exact p,
   n; refuses when fewer than 4 pairs (nothing statistically
   meaningful below that).

Neither computation is a hard verdict; both feed the report and
diagnostic-audit narrative. The module is deliberately thin — the
underlying maths lives in the equation register.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

import numpy as np

MIN_PAIRS_FOR_KENDALL = 4
LOSS_RESIDUAL_TOLERANCE_FRAC = 0.15   # 15 % of P_in for "balances"


@dataclass
class LossDecomposition:
    """Three-way loss check per Veinott ch 5-6 (SECONDARY_SOURCE_ONLY —
    see equation_register EQ-24). Applied at the operating point (rated
    voltage + no-load stall)."""
    p_in_electrical_w:  float
    p_stator_i2r_w:     float
    p_fw_from_sweep_w:  float
    p_residual_w:       float          # P_in − (I²R + P_fw)
    residual_frac:      float          # |p_residual| / p_in_electrical
    balances_within:    bool           # residual_frac ≤ 0.15
    verdict:            str
    note:               str = (
        "P_residual attributed to backward-field rotor loss (single-phase "
        "cap-run / PSC topology, Veinott 1959 ch 5-6, SECONDARY_SOURCE_ONLY "
        "citation). Positive residual up to ~15 % of P_in is expected; "
        "larger magnitude flags a measurement or fit disagreement — check "
        "R_hot temperature correction and P_fw sweep quality."
    )

    def as_dict(self) -> dict:
        return asdict(self)


def three_way_loss(p_in_electrical_w: float,
                    i_rms_a: float,
                    r_hot_ohm: float,
                    p_fw_from_sweep_w: float) -> LossDecomposition:
    """Compute the residual loss after subtracting stator I²R and
    friction+windage (from the PART H sweep intercept)."""
    p_stator = float(i_rms_a) ** 2 * float(r_hot_ohm)
    p_res = float(p_in_electrical_w) - p_stator - float(p_fw_from_sweep_w)
    frac = abs(p_res) / p_in_electrical_w if p_in_electrical_w > 0 else float("inf")
    balances = frac <= LOSS_RESIDUAL_TOLERANCE_FRAC and p_res >= 0
    if p_in_electrical_w <= 0:
        verdict = ("INSUFFICIENT_DATA — P_in_electrical <= 0; nothing to "
                   "decompose.")
    elif balances:
        verdict = (f"BALANCES — residual {p_res:.1f} W is "
                   f"{100*frac:.1f}% of P_in, plausibly the single-phase "
                   f"backward-field rotor loss (Veinott).")
    elif p_res < 0:
        verdict = (f"OVERSUBTRACTED — I²R + P_fw exceeds P_in by "
                   f"{-p_res:.1f} W ({100*frac:.1f}% of P_in). Check "
                   "R_hot temperature correction (EQ-01/EQ-09) or the "
                   "PART H sweep intercept — one of them is over-reporting.")
    else:
        verdict = (f"LARGE_RESIDUAL — residual {p_res:.1f} W is "
                   f"{100*frac:.1f}% of P_in (> 15 %). Backward-field "
                   "rotor loss for a well-designed cap-run motor should be "
                   "≤ 15 % — check for stuck centrifugal switch, drifted "
                   "run cap, or eccentric air gap.")
    return LossDecomposition(
        p_in_electrical_w=float(p_in_electrical_w),
        p_stator_i2r_w=round(p_stator, 2),
        p_fw_from_sweep_w=float(p_fw_from_sweep_w),
        p_residual_w=round(p_res, 2),
        residual_frac=round(frac, 4),
        balances_within=balances,
        verdict=verdict,
    )


@dataclass
class KendallResult:
    """Kendall τ-b rank correlation between two independent scoring axes.
    Refuses when n < MIN_PAIRS_FOR_KENDALL."""
    n: int
    tau: float | None
    p_value: float | None
    refused: bool
    refused_reason: str

    def as_dict(self) -> dict:
        return asdict(self)


def rank_correlation(scores_a: Sequence[float],
                      scores_b: Sequence[float]) -> KendallResult:
    """Compute τ-b (tie-corrected) between two rankings.

    Args:
        scores_a: iterable of same length as scores_b
        scores_b: iterable of same length as scores_a
    """
    a = np.asarray(scores_a, dtype=float)
    b = np.asarray(scores_b, dtype=float)
    if a.size != b.size:
        raise ValueError("scores_a and scores_b must have the same length")
    if a.size < MIN_PAIRS_FOR_KENDALL:
        return KendallResult(
            n=int(a.size), tau=None, p_value=None,
            refused=True,
            refused_reason=(f"n={a.size} < {MIN_PAIRS_FOR_KENDALL} — "
                             "Kendall τ-b has no useful statistical power "
                             "below 4 pairs; refuse rather than report a "
                             "non-defensible correlation."),
        )
    # D-105 (Prompt 2 §6): zero-variance guard. If either input is
    # constant (all values equal) scipy.stats.kendalltau returns NaN
    # silently — that's a false negative dressed as a real correlation.
    # Refuse explicitly and name the cause: the tested fleet doesn't
    # span multiple quality bands, so no rank correlation is defined.
    # See DEVIATIONS_LOG D-19 (workshop was seeded with pre-repair
    # LOW-quality references specifically to prevent this).
    a_uniq = len(set(a.tolist()))
    b_uniq = len(set(b.tolist()))
    if a_uniq < 2 or b_uniq < 2:
        which = ("scores_a" if a_uniq < 2 else "scores_b")
        return KendallResult(
            n=int(a.size), tau=None, p_value=None, refused=True,
            refused_reason=(
                f"insufficient spread in the tested sample — {which} has "
                f"only {min(a_uniq, b_uniq)} unique value(s); requires "
                "motors spanning multiple quality bands (see D-19)."),
        )
    from scipy.stats import kendalltau
    tau, p = kendalltau(a, b)
    # Post-hoc: scipy may still return NaN under a pathological tie
    # pattern that the unique-count guard didn't catch. Refuse there too.
    if not (tau == tau) or not (p == p):     # NaN check
        return KendallResult(
            n=int(a.size), tau=None, p_value=None, refused=True,
            refused_reason=(
                "scipy.stats.kendalltau returned NaN — degenerate tie "
                "pattern in the inputs. Report insufficient spread rather "
                "than fabricating a correlation."),
        )
    return KendallResult(
        n=int(a.size),
        tau=float(tau),
        p_value=float(p),
        refused=False,
        refused_reason="",
    )


if __name__ == "__main__":
    # Self-check — synthetic balanced decomposition + perfect concordance
    d = three_way_loss(p_in_electrical_w=800.0, i_rms_a=4.0,
                        r_hot_ohm=2.5, p_fw_from_sweep_w=60.0)
    assert d.balances_within is True, d
    print(d.verdict)

    k = rank_correlation([1, 2, 3, 4, 5], [10, 20, 30, 40, 50])
    assert k.tau is not None and abs(k.tau - 1.0) < 1e-9, k
    print(f"Kendall τ-b (perfect concordance) = {k.tau}, p = {k.p_value:.4f}")

    k_no = rank_correlation([1, 2, 3], [10, 20, 30])
    assert k_no.refused is True
    print(f"Refused on n=3: {k_no.refused_reason}")
