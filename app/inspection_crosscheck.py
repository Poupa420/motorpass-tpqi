"""D-90 (PART E2 / E3) — cross-check operator inspection answers against
sensor signatures. When answer and sensor disagree, emit an explicit
contradiction (never silently averaged).

Cross-check matrix per the remediation plan E2. Each row is an
`ExpectedSignature`: given an operator answer, name the sensor signals
that should co-occur. `check_contradictions()` inspects a
DiagnosticPrimitives object and reports any disagreement.

Contradictions are surfaced in their own top-level list, feed the
Bayesian engine as evidence-conflict terms, and are never buried inside
another verdict.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass
class ExpectedSignature:
    """Given operator answer `answer_key == answer_value`, expect the
    listed sensor `signal` to sit in `expected_range` (or above/below
    a `threshold`)."""
    answer_key: str
    answer_value: str
    signal: str                     # DiagnosticPrimitives field name
    direction: str                  # "up" | "down" | "value"
    threshold: float | None = None  # numeric threshold (or None for value)
    expected_value: str | None = None
    plain_expected: str = ""


CROSSCHECK_MATRIX: list[ExpectedSignature] = [
    # bearing rumble / grinding → mechanical θ and fw loss elevated
    ExpectedSignature("bearing_sound", "rumble", "t_shaft_localisation_c",
                      "up", threshold=5.0,
                      plain_expected="θ_mech (T_shaft − mean(T_fan, T_cable)) > 5 K"),
    ExpectedSignature("bearing_sound", "grinding", "t_shaft_localisation_c",
                      "up", threshold=8.0,
                      plain_expected="θ_mech elevated (bearing damage advanced)"),
    # notchy / seized hand spin → mechanical θ elevated
    ExpectedSignature("hand_spin", "notchy", "t_shaft_localisation_c",
                      "up", threshold=5.0,
                      plain_expected="θ_mech elevated (bearing/rotor drag)"),
    ExpectedSignature("hand_spin", "seized", "t_shaft_localisation_c",
                      "up", threshold=10.0,
                      plain_expected="θ_mech severely elevated (near-lockup)"),
    # fan cowl blocked → CEI low, τ high, ΔT∞ high
    ExpectedSignature("fan_cowl_airway", "heavily_blocked", "cei",
                      "down", threshold=0.3,
                      plain_expected="CEI < 0.3 (little heat reaches fan exit)"),
    ExpectedSignature("fan_cowl_airway", "partly_blocked", "cei",
                      "down", threshold=0.5,
                      plain_expected="CEI < 0.5"),
    # fan cracked / missing → CEI low, θ_rotor low
    ExpectedSignature("fan_condition", "cracked", "cei",
                      "down", threshold=0.4,
                      plain_expected="CEI < 0.4 (partial cooling loss)"),
    ExpectedSignature("fan_condition", "missing", "cei",
                      "down", threshold=0.2,
                      plain_expected="CEI < 0.2 (no fan → convective loss only)"),
    # burnout oven used → P_core elevated, θ_elec elevated
    ExpectedSignature("burnout_oven_used", "yes", "t_cable_localisation_c",
                      "up", threshold=8.0,
                      plain_expected="θ_elec elevated (core lamination damage from bake)"),
    # winding scorched / discoloured → θ_elec elevated
    ExpectedSignature("winding_visual", "scorched", "t_cable_localisation_c",
                      "up", threshold=5.0,
                      plain_expected="θ_elec elevated (evidence of prior over-heat)"),
    ExpectedSignature("winding_visual", "discoloured", "t_cable_localisation_c",
                      "up", threshold=3.0,
                      plain_expected="θ_elec somewhat elevated"),
    # air gap eccentric → 1× burst amplitude up + I_NL up
    ExpectedSignature("air_gap_feeler_check", "eccentric", "burst_dominant_verdict",
                      "value", expected_value="unbalance",
                      plain_expected="1× shaft harmonic dominant (unbalance/eccentricity)"),
    # centrifugal switch not clicking → I_NL up + θ_elec up (start cap connected)
    ExpectedSignature("centrifugal_switch_click", "no", "i_nl_over_i_fl",
                      "up", threshold=0.60,
                      plain_expected="I_NL/I_FL > 0.6 (start cap remains in circuit)"),
    # radial play noticeable → 1× and 2× burst amplitude up + θ_mech up
    ExpectedSignature("radial_play", "noticeable", "burst_dominant_verdict",
                      "value", expected_value="unbalance",
                      plain_expected="1×/2× shaft harmonics elevated"),
    # mounting feet bent / cracked → 0.5-5 Hz band RMS up + bolted-vs-unbolted ratio up
    ExpectedSignature("mounting_feet", "bent", "vib_band_rms_low_g",
                      "up", threshold=0.05,
                      plain_expected="0.5-5 Hz band RMS > 0.05 g (rigid-body excitation)"),
    ExpectedSignature("mounting_feet", "cracked", "vib_band_rms_low_g",
                      "up", threshold=0.08,
                      plain_expected="0.5-5 Hz band RMS > 0.08 g"),
]


@dataclass
class Contradiction:
    """Emitted when operator answer predicts a signal the sensors don't show,
    or when a sensor signal contradicts the operator's answer."""
    answer_key: str
    answer_value: str
    signal: str
    measured_value: float | str | None
    expected: str
    kind: str                        # "answer_says_but_sensor_silent" | "sensor_says_but_answer_denies"
    plain: str

    def as_dict(self) -> dict:
        return asdict(self)


def _check_up(sig: ExpectedSignature, prim, prim_val) -> Contradiction | None:
    """Sensor should be UP (above threshold); if it's None or below, contradict."""
    if prim_val is None:
        return Contradiction(
            answer_key=sig.answer_key, answer_value=sig.answer_value,
            signal=sig.signal, measured_value=None, expected=sig.plain_expected,
            kind="answer_says_but_sensor_silent",
            plain=(f"Operator reported {sig.answer_key} = {sig.answer_value}, "
                   f"expected {sig.plain_expected}, but {sig.signal} is null "
                   f"— sensor chain not reporting."),
        )
    if isinstance(prim_val, (int, float)) and sig.threshold is not None:
        if prim_val < sig.threshold:
            return Contradiction(
                answer_key=sig.answer_key, answer_value=sig.answer_value,
                signal=sig.signal, measured_value=round(float(prim_val), 3),
                expected=sig.plain_expected,
                kind="answer_says_but_sensor_disagrees",
                plain=(f"Operator reported {sig.answer_key} = {sig.answer_value}, "
                       f"expected {sig.plain_expected}, but {sig.signal} = "
                       f"{prim_val:.3f} is below threshold {sig.threshold}."),
            )
    return None


def _check_down(sig: ExpectedSignature, prim, prim_val) -> Contradiction | None:
    """Sensor should be DOWN (below threshold); if it's None or above, contradict."""
    if prim_val is None:
        return None                              # can't disprove absence
    if isinstance(prim_val, (int, float)) and sig.threshold is not None:
        if prim_val > sig.threshold:
            return Contradiction(
                answer_key=sig.answer_key, answer_value=sig.answer_value,
                signal=sig.signal, measured_value=round(float(prim_val), 3),
                expected=sig.plain_expected,
                kind="answer_says_but_sensor_disagrees",
                plain=(f"Operator reported {sig.answer_key} = {sig.answer_value}, "
                       f"expected {sig.plain_expected}, but {sig.signal} = "
                       f"{prim_val:.3f} is above threshold {sig.threshold}."),
            )
    return None


def _check_value(sig: ExpectedSignature, prim, prim_val) -> Contradiction | None:
    if prim_val is None:
        return Contradiction(
            answer_key=sig.answer_key, answer_value=sig.answer_value,
            signal=sig.signal, measured_value=None, expected=sig.plain_expected,
            kind="answer_says_but_sensor_silent",
            plain=(f"Operator reported {sig.answer_key} = {sig.answer_value}, "
                   f"expected {sig.plain_expected}, but {sig.signal} is null."),
        )
    if sig.expected_value and isinstance(prim_val, str):
        if sig.expected_value.lower() not in prim_val.lower():
            return Contradiction(
                answer_key=sig.answer_key, answer_value=sig.answer_value,
                signal=sig.signal, measured_value=prim_val,
                expected=sig.plain_expected,
                kind="answer_says_but_sensor_disagrees",
                plain=(f"Operator reported {sig.answer_key} = {sig.answer_value}, "
                       f"expected verdict containing '{sig.expected_value}', "
                       f"got '{prim_val}'."),
            )
    return None


def check_contradictions(inspection_answers: dict, primitives) -> list[Contradiction]:
    """Walk the cross-check matrix and return every contradiction found.

    Args:
        inspection_answers: {question_key: chosen_option} from an InspectionResult.
        primitives: DiagnosticPrimitives (any object with the field names
                    referenced by the matrix; test doubles work).

    Returns list of Contradiction (empty when everything agrees).
    """
    contradictions = []
    for sig in CROSSCHECK_MATRIX:
        answer = inspection_answers.get(sig.answer_key)
        if answer != sig.answer_value:
            continue
        prim_val = getattr(primitives, sig.signal, None)
        if sig.direction == "up":
            c = _check_up(sig, primitives, prim_val)
        elif sig.direction == "down":
            c = _check_down(sig, primitives, prim_val)
        else:
            c = _check_value(sig, primitives, prim_val)
        if c is not None:
            contradictions.append(c)
    return contradictions
