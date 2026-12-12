"""D-74: Bayesian diagnostic engine (parallel view)."""
import pytest
from app.bayes_diagnostics import (
    rank_faults, PRIORS, _LIKELIHOODS, _DEFAULT_LIK,
)
from app.diagnostics import DiagnosticPrimitives


def test_priors_sum_to_one():
    assert abs(sum(PRIORS.values()) - 1.0) < 1e-6


def test_empty_evidence_posterior_equals_prior():
    r = rank_faults(DiagnosticPrimitives())
    posteriors = {h["fault_id"]: h["posterior"] for h in r.ranked}
    for fault, prior in PRIORS.items():
        assert abs(posteriors[fault] - prior) < 1e-6


def test_motor_1_shape_air_gap_or_bearings_dominate():
    """With PI OVER_RANGE (vetoing shorts, per D-39) and has_pump=False
    (vetoing stuck-switch, per D-39), the mechanical hypotheses should
    dominate — matches the rule engine's D-40 verdict."""
    prim = DiagnosticPrimitives(
        i_nl_over_i_fl=0.89, vib_ratio=2.0, sound_ratio=5.6,
        pi_band="OVER_RANGE", has_pump=False,
    )
    r = rank_faults(prim)
    top = r.ranked[0]["fault_id"]
    assert top in ("air_gap_eccentricity", "worn_bearings", "rotor_imbalance")


def test_pi_failed_dominates_insulation():
    prim = DiagnosticPrimitives(pi_band="FAILED")
    r = rank_faults(prim)
    assert r.ranked[0]["fault_id"] == "insulation_breakdown"


def test_pi_healthy_downweights_shorts():
    """Independence: PI OVER_RANGE alone should push shorted_stator_turns_few
    posterior BELOW its prior."""
    r_none = rank_faults(DiagnosticPrimitives())
    r_pi = rank_faults(DiagnosticPrimitives(pi_band="OVER_RANGE"))
    p_none = next(h["posterior"] for h in r_none.ranked
                    if h["fault_id"] == "shorted_stator_turns_few")
    p_pi = next(h["posterior"] for h in r_pi.ranked
                  if h["fault_id"] == "shorted_stator_turns_few")
    assert p_pi < p_none


def test_hand_check_smooth_downweights_bearings():
    r_none = rank_faults(DiagnosticPrimitives(vib_ratio=2.0))
    r_sm = rank_faults(DiagnosticPrimitives(vib_ratio=2.0, hand_spin="smooth"))
    p_none = next(h["posterior"] for h in r_none.ranked
                    if h["fault_id"] == "worn_bearings")
    p_sm = next(h["posterior"] for h in r_sm.ranked
                  if h["fault_id"] == "worn_bearings")
    assert p_sm < p_none


def test_json_roundtrip():
    import json
    r = rank_faults(DiagnosticPrimitives(vib_ratio=2.0, radial_play="yes"))
    back = json.loads(json.dumps(r.as_dict()))
    assert "ranked" in back and back["ranked"][0]["posterior"] > 0
