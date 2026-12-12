"""D-74 (Session 3) — Bayesian diagnostic engine (parallel view).

Not a replacement for the rule engine (app/diagnostics.py D-37→D-40) — an
INDEPENDENT probabilistic ranking of the same 10 faults. Ships to enable
A/B comparison against the rule engine as fleet data accumulates. Rule
engine remains the primary UI-facing output; Bayesian output tagged as
"Bayes view" behind an operator toggle (UI wiring pending Session 4).

Model:
    Posterior P(fault | evidence) ∝ P(fault) · ∏ P(evidence_i | fault)
    computed in log-domain for numerical stability.

Priors: workshop experience per D-19 (LOW-quality motors deliberately
sourced to build a fault distribution). Provisional — will refit at n=30
along with the D-45 weight refit.

Likelihoods: expert-elicited conditional probabilities per fault. Each
primitive (elevated I_NL, PI band, vib ratio, hand-check answer, …) has
a per-fault likelihood in the 0.05 – 0.95 range; extreme 0/1 avoided
because the model must handle noisy sensors + operator uncertainty.

Cited references for the general Bayesian-diagnosis pattern:
  • Pearl, Judea. Probabilistic Reasoning in Intelligent Systems (1988)
    ch 2 — Bayes as a "belief revision" rule.
  • Jensen & Nielsen, Bayesian Networks and Decision Graphs (2007)
    ch 5 — expert-elicited CPT construction.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from math import exp, log

from .diagnostics import DiagnosticPrimitives

# ─────────────────────────────────────────────────────────────────────────────
# Priors — provisional (D-19-informed). Sum to 1.
# Rationale per D-19: this workshop deliberately sources "runs-but-noisy"
# LOW motors to seed the fault distribution. Bearings + eccentricity + stuck
# switch dominate; broken bars + supply anomalies rare.
# ─────────────────────────────────────────────────────────────────────────────
PRIORS = {
    "worn_bearings":              0.25,
    "air_gap_eccentricity":       0.18,
    "stuck_centrifugal_switch":   0.12,
    "run_capacitor_drift":        0.10,
    "shorted_stator_turns_few":   0.10,
    "rotor_imbalance":            0.08,
    "fan_or_cooling_deficient":   0.07,
    "insulation_breakdown":       0.05,
    "voltage_supply_anomaly":     0.03,
    "broken_rotor_bar":           0.02,
}
assert abs(sum(PRIORS.values()) - 1.0) < 1e-6, "priors must sum to 1"


# ─────────────────────────────────────────────────────────────────────────────
# Likelihoods: P(evidence = TRUE | fault). Elicited per D-37/D-38/D-39/D-40
# rule-library symptom weights. Where the rule library had STRONG=weight-3,
# likelihood ≈ 0.85; MODERATE=2 ≈ 0.65; WEAK=1 ≈ 0.35. Absent evidence
# defaults to the fault's baseline (~0.15).
#
# Each entry: primitive_condition → {fault_id: P(condition | fault)}.
# Missing (fault_id, condition) → 0.15 (weak prior).
# ─────────────────────────────────────────────────────────────────────────────
_LIKELIHOODS = {
    "i_nl_over_i_fl_UP": {          # elevated no-load current
        "shorted_stator_turns_few":   0.85,
        "stuck_centrifugal_switch":   0.85,
        "air_gap_eccentricity":       0.65,
        "worn_bearings":              0.35,
        "broken_rotor_bar":           0.35,
        "insulation_breakdown":       0.15,
    },
    "vib_ratio_UP": {                # Sub-D vibration ratio elevated
        "worn_bearings":              0.85,
        "air_gap_eccentricity":       0.85,
        "rotor_imbalance":            0.85,
        "fan_or_cooling_deficient":   0.35,
    },
    "sound_ratio_UP": {
        "worn_bearings":              0.85,
        "air_gap_eccentricity":       0.85,
        "rotor_imbalance":            0.65,
    },
    "pi_FAILED": {                   # megger dead-short
        "insulation_breakdown":       0.95,
    },
    "pi_HEALTHY_OR_OVERRANGE": {     # good insulation
        # These veto insulation and shorted-turns per D-38/D-39 in the rule
        # engine. In Bayesian view we encode as strong evidence AGAINST
        # those faults via a LOW likelihood (0.05).
        "insulation_breakdown":       0.05,
        "shorted_stator_turns_few":   0.05,
    },
    "cap_delta_pct_OUT_OF_BAND": {   # µF > ±10 %
        "run_capacitor_drift":        0.90,
    },
    "hand_spin_grinding": {
        "worn_bearings":              0.90,
        "air_gap_eccentricity":       0.60,
    },
    "hand_spin_smooth": {
        "worn_bearings":              0.10,
    },
    "radial_play_yes": {
        "worn_bearings":              0.90,
        "air_gap_eccentricity":       0.75,
    },
    "radial_play_no": {
        "worn_bearings":              0.10,
        "air_gap_eccentricity":       0.20,
    },
    "has_pump_False": {
        "stuck_centrifugal_switch":   0.02,   # near-veto per D-39
    },
    "switch_caps_freshly_serviced_yes": {
        "stuck_centrifugal_switch":   0.02,
        "run_capacitor_drift":        0.15,
    },
    "v_mains_OUT_OF_BAND": {
        "voltage_supply_anomaly":     0.95,
    },
}
_DEFAULT_LIK = 0.15


# ─────────────────────────────────────────────────────────────────────────────
# Evidence extraction
# ─────────────────────────────────────────────────────────────────────────────
def _extract_evidence(prim: DiagnosticPrimitives) -> list[str]:
    """Convert primitives to a list of active evidence tags."""
    from .diagnostics import _band_up  # reuse existing threshold logic
    ev: list[str] = []
    if prim.i_nl_over_i_fl is not None and _band_up("i_nl_over_i_fl", prim.i_nl_over_i_fl):
        ev.append("i_nl_over_i_fl_UP")
    if prim.vib_ratio is not None and _band_up("vib_ratio", prim.vib_ratio):
        ev.append("vib_ratio_UP")
    if prim.sound_ratio is not None and _band_up("sound_ratio", prim.sound_ratio):
        ev.append("sound_ratio_UP")
    if prim.pi_band in ("FAILED", "FAULT"):          # D-177: FAULT = intact-check fail
        ev.append("pi_FAILED")
    if prim.pi_band in ("HEALTHY", "GOOD", "EXCELLENT", "OVER_RANGE", "INTACT"):
        ev.append("pi_HEALTHY_OR_OVERRANGE")
    if prim.cap_delta_run_pct is not None and abs(prim.cap_delta_run_pct) > 10.0:
        ev.append("cap_delta_pct_OUT_OF_BAND")
    if prim.hand_spin == "grinding":
        ev.append("hand_spin_grinding")
    if prim.hand_spin == "smooth":
        ev.append("hand_spin_smooth")
    if prim.radial_play == "yes":
        ev.append("radial_play_yes")
    if prim.radial_play == "no":
        ev.append("radial_play_no")
    if prim.has_pump is False:
        ev.append("has_pump_False")
    if prim.switch_caps_freshly_serviced == "yes":
        ev.append("switch_caps_freshly_serviced_yes")
    if prim.v_mains_mean is not None and (prim.v_mains_mean > 253 or prim.v_mains_mean < 207):
        ev.append("v_mains_OUT_OF_BAND")
    return ev


def _log_lik(evidence_tag: str, fault: str) -> float:
    """log P(evidence_tag | fault). Missing entries → log(_DEFAULT_LIK)."""
    return log(_LIKELIHOODS.get(evidence_tag, {}).get(fault, _DEFAULT_LIK))


# ─────────────────────────────────────────────────────────────────────────────
# Posterior + ranking
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class BayesResult:
    ranked: list                 # list[dict] with fault_id + posterior + evidence
    evidence: list               # active evidence tags
    engine_version: str = "bayes-1.0"

    def as_dict(self) -> dict:
        return asdict(self)


def rank_faults(prim: DiagnosticPrimitives) -> BayesResult:
    """Rank the 10 faults by posterior probability given the primitives."""
    evidence = _extract_evidence(prim)
    log_scores: dict[str, float] = {}
    for fault, prior in PRIORS.items():
        s = log(prior)
        for tag in evidence:
            s += _log_lik(tag, fault)
        log_scores[fault] = s
    # Normalise: subtract max for numerical stability, then softmax
    m = max(log_scores.values())
    ex = {f: exp(s - m) for f, s in log_scores.items()}
    z = sum(ex.values())
    posteriors = {f: v / z for f, v in ex.items()}

    ranked = [{"fault_id": f, "posterior": round(p, 4),
               "posterior_pct": round(100.0 * p, 1)}
              for f, p in sorted(posteriors.items(), key=lambda fp: (-round(fp[1], 4), fp[0]))]
    return BayesResult(ranked=ranked, evidence=evidence)


if __name__ == "__main__":
    # ponytail: single self-check on motor 24072026#1's primitives.
    prim = DiagnosticPrimitives(
        i_nl_over_i_fl=0.89, vib_ratio=2.0, sound_ratio=5.6,
        pi_band="OVER_RANGE", has_pump=False,
    )
    r = rank_faults(prim)
    print("Bayesian ranking, motor #1 shape:")
    for h in r.ranked[:5]:
        print(f"  {h['posterior_pct']:5.1f}%  {h['fault_id']}")
    top = r.ranked[0]["fault_id"]
    # PI OVER_RANGE + has_pump=False → shorted_turns + stuck_switch strongly
    # downweighted; air_gap + worn_bearings should dominate.
    assert top in ("air_gap_eccentricity", "worn_bearings", "rotor_imbalance"), top
