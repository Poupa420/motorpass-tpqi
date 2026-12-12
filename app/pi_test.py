"""Megger step — IEEE Std 43-2013 (D-10, D-177).

Pure logic. The GUI drives the countdown and prompts the operator; this
module classifies the numbers.

D-177 (user decision 2026-10-24): the step answers one question — is the
winding intact (no short to frame)? — from readings at 1 min and 3 min
(`compute_ir_check`). `compute_pi` (PI = R_10min / R_1min) stays only so
archived motors keep loading and replaying.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Optional

from .config import (
    IR_MIN_MOHM,
    KKTC_TZ,
    PI_BAND_DANGEROUS_MAX,
    PI_BAND_GOOD_MAX,
    PI_BAND_QUESTIONABLE_MAX,
    PI_METER_MAX_MOHM,
    PI_RANGE_MOHM,
    PI_TEST_VOLTAGE_V,
)


def classify_pi(pi: float) -> str:
    """IEEE 43-2013 Table 2 verdicts."""
    if pi < PI_BAND_DANGEROUS_MAX:      return "DANGEROUS"        # < 1.0
    if pi < PI_BAND_QUESTIONABLE_MAX:   return "QUESTIONABLE"     # 1.0–2.0
    if pi < PI_BAND_GOOD_MAX:           return "GOOD"             # 2.0–4.0
    return "EXCELLENT"                                            # ≥ 4.0


def plain_verdict(pi: float, r10_mohm: float,
                   r1_mohm: float | None = None) -> str:
    """One-line operator-facing summary. If BOTH R@1min and R@10min are at
    the meter's over-range ceiling, PI cannot be measured but insulation is
    known to be very high — report accordingly instead of the misleading
    'PI=1.00 QUESTIONABLE' that results from 2000/2000."""
    ceil = PI_METER_MAX_MOHM * 0.95
    if (r1_mohm is not None and r1_mohm >= ceil and r10_mohm >= ceil):
        return (f"Both R@1min and R@10min at meter over-range "
                f"(≥ {PI_METER_MAX_MOHM:g} MΩ) — insulation is HIGH / healthy. "
                f"PI ratio cannot be measured (would need a higher-range megger); "
                f"the absolute reading is the useful signal here.")
    band = classify_pi(pi)
    r_note = "insulation R low" if r10_mohm < 5 else "insulation R OK"
    verdicts = {
        "DANGEROUS":    "Do NOT return to service — replace or dry-out the winding.",
        "QUESTIONABLE": "Marginal insulation — flag for a repeat test after service.",
        "GOOD":         "Insulation acceptable for return to service.",
        "EXCELLENT":    "Insulation in excellent condition.",
    }
    return f"PI = {pi:.2f} ({band}). {verdicts[band]}  ({r_note}.)"


@dataclass
class PiResult:
    r_1min_mohm: float
    r_10min_mohm: Optional[float]   # D-177: None for the 1/3-min intact check
    pi: Optional[float]      # D-144: None = not measurable (over-range / grounded)
    band: str
    test_voltage_v: int
    verdict: str
    dated: str = ""
    # D-92 (PART M): IEEE 43-2013 scope + interpretability flags.
    # Written on every PiResult so downstream (report, review UI) sees them.
    ieee43_in_scope: bool = True
    scope_note: str = ""
    interpretability_note: str = ""
    # D-177: 1/3-min intact check. An over-range reading is a censored lower
    # bound: value = meter max with its flag set — never the "1" on the display.
    r_3min_mohm: Optional[float] = None
    r_1min_over_range: bool = False
    r_3min_over_range: bool = False
    method: str = "pi_1min_10min"

    def __post_init__(self):
        if not self.dated:
            self.dated = datetime.now(KKTC_TZ).isoformat(timespec="seconds")

    def as_dict(self) -> dict:
        return asdict(self)


# D-92 (PART M) — IEEE 43-2013 scope + interpretability constants.
# IEEE 43-2013 §1 (Scope) applies to rotating machines rated 750 W or greater;
# explicitly does NOT apply to fractional-horsepower machines. Cross-confirmed
# via the IEEE SA abstract page and multiple secondary sources
# (2026-09-05 web search); scope statement is VERIFIED even though the full
# standard is paywalled.
IEEE_43_MIN_RATED_KW = 0.75
# IEEE 43-2013 Clause 12.2.2: if the 1-minute reading exceeds 5 000 MΩ the
# calculated PI may not be a meaningful measure and may be disregarded.
IEEE_43_IR1_MEANINGFUL_MAX_MOHM = 5000.0
SCOPE_NOTE_OUT_OF_SCOPE = (
    "IEEE Std 43-2013 §1 (Scope) applies to rotating machines rated 750 W "
    "or greater; motors below 0.75 kW are explicitly out of scope of the "
    "standard. Reported as raw insulation resistance only — no PI verdict."
)
INTERPRETABILITY_NOTE_HIGH_IR1 = (
    "IEEE Std 43-2013 Clause 12.2.2: 1-minute insulation resistance "
    ">= 5 000 MΩ makes the calculated PI ratio not meaningful (leakage "
    "current below instrument sensitivity). PI value reported for record "
    "only — DO NOT act on it."
)


def compute_pi(r_1min_mohm: float, r_10min_mohm: float,
                 p_rated_kw: float | None = None) -> PiResult:
    """Compute PI + verdict. Raises ValueError on out-of-range inputs.
    R = 0 is a legitimate 'grounded winding' outcome (dead-short display on
    the meter) — recorded as PI=0 with a FAILED verdict, not an exception."""
    lo, hi = PI_RANGE_MOHM
    for name, v in (("R@1min", r_1min_mohm), ("R@10min", r_10min_mohm)):
        if not (lo <= v <= hi):
            raise ValueError(
                f"{name} = {v} MΩ outside plausible range {lo}–{hi} MΩ")
    # Grounded winding (either reading is a dead short) → the motor is
    # electrically unsafe. Return a FAILED result rather than crashing.
    if r_1min_mohm <= 0 or r_10min_mohm <= 0:
        return PiResult(
            r_1min_mohm=round(r_1min_mohm, 2),
            r_10min_mohm=round(r_10min_mohm, 2),
            # D-144: R10/R1 is a real ratio when R1 > 0 (R10 = 0 → PI 0.0);
            # with R1 = 0 it is undefined → None, never a stored 0.0.
            pi=round(r_10min_mohm / r_1min_mohm, 3) if r_1min_mohm > 0 else None,
            band="FAILED",
            test_voltage_v=PI_TEST_VOLTAGE_V,
            verdict=("Winding is grounded (0 MΩ on the megger). Motor is "
                     "unsafe to run — do NOT re-energise. Insulation "
                     "breakdown; return for full rewind."),
        )
    pi = r_10min_mohm / r_1min_mohm
    band = classify_pi(pi)
    # If both readings are at the meter's over-range ceiling, override the
    # numeric band with "OVER_RANGE" so a healthy insulation isn't mis-
    # reported as QUESTIONABLE.
    ceil = PI_METER_MAX_MOHM * 0.95
    over_range = r_1min_mohm >= ceil and r_10min_mohm >= ceil
    if over_range:
        band = "OVER_RANGE"

    # D-92 (PART M): IEEE 43 scope + IR1-too-high interpretability gates.
    ieee43_in_scope = True
    scope_note = ""
    interp_note = ""
    if p_rated_kw is not None and p_rated_kw < IEEE_43_MIN_RATED_KW:
        ieee43_in_scope = False
        scope_note = SCOPE_NOTE_OUT_OF_SCOPE
        # No PI verdict for fractional-hp — raw resistance is the only signal.
        band = "OUT_OF_SCOPE"
        verdict = (
            f"IEEE 43 out-of-scope for {p_rated_kw:.2f} kW motor "
            f"(< 0.75 kW). Raw insulation R at 1 min = "
            f"{r_1min_mohm:.1f} MΩ, at 10 min = {r_10min_mohm:.1f} MΩ. "
            "No standard-referenced PI verdict."
        )
    elif r_1min_mohm >= IEEE_43_IR1_MEANINGFUL_MAX_MOHM:
        interp_note = INTERPRETABILITY_NOTE_HIGH_IR1
        band = "IR1_ABOVE_MEANINGFUL_THRESHOLD"
        verdict = (
            f"IR@1min = {r_1min_mohm:.0f} MΩ exceeds IEEE 43-2013 §12.2.2 "
            "meaningfulness ceiling (5 000 MΩ). PI value reported for "
            "record; do NOT act on it. Insulation is HIGH."
        )
    else:
        verdict = plain_verdict(pi, r_10min_mohm, r_1min_mohm)

    return PiResult(
        r_1min_mohm=round(r_1min_mohm, 2),
        r_10min_mohm=round(r_10min_mohm, 2),
        # D-144: both readings saturated at the meter ceiling → the ratio is
        # not a measurement (it was stored as 1.0); the band says why.
        pi=None if over_range else round(pi, 3),
        band=band,
        test_voltage_v=PI_TEST_VOLTAGE_V,
        verdict=verdict,
        ieee43_in_scope=ieee43_in_scope,
        scope_note=scope_note,
        interpretability_note=interp_note,
    )


def parse_megger_entry(choice: str, number: Optional[float]) -> tuple[float, bool]:
    """D-177: the operator's dialog choice → (MΩ, over_range). The Meco-G
    shows "1" / OL when over range: that is ≥ meter max, never 1 MΩ. A typed
    number at or above the meter max is over range too (it cannot display
    more)."""
    if choice == "over_range":
        return PI_METER_MAX_MOHM, True
    if choice == "short":
        return 0.0, False
    if number is None:
        raise ValueError("no megger number entered")
    return float(number), float(number) >= PI_METER_MAX_MOHM


def compute_ir_check(r_1min_mohm: float, r_3min_mohm: float,
                     r1_over: bool = False, r3_over: bool = False,
                     p_rated_kw: float | None = None) -> PiResult:
    """D-177: winding INTACT when both readings are ≥ IR_MIN_MOHM (IEEE 43
    Table 3, random-wound < 1 kV), else FAULT naming the failed reading(s).
    A fall between 1 and 3 min is reported. No PI ratio."""
    lo, hi = PI_RANGE_MOHM
    for name, v in (("R@1min", r_1min_mohm), ("R@3min", r_3min_mohm)):
        if not (lo <= v <= hi):
            raise ValueError(f"{name} = {v} MΩ outside plausible range {lo}–{hi} MΩ")
    o1 = r1_over or r_1min_mohm >= PI_METER_MAX_MOHM
    o3 = r3_over or r_3min_mohm >= PI_METER_MAX_MOHM
    r1 = PI_METER_MAX_MOHM if o1 else round(r_1min_mohm, 2)
    r3 = PI_METER_MAX_MOHM if o3 else round(r_3min_mohm, 2)

    def txt(r: float, over: bool) -> str:
        return f"≥ {PI_METER_MAX_MOHM:g} MΩ" if over else f"{r:g} MΩ"

    low = [f"{txt(r, o)} at {n}" for r, o, n in ((r1, o1, "1 min"), (r3, o3, "3 min"))
           if r < IR_MIN_MOHM]
    if low:
        band = "FAULT"
        short = " 0 MΩ = short to frame." if min(r1, r3) <= 0 else ""
        verdict = (f"Winding FAULT — insulation {' and '.join(low)} is below the "
                   f"IEEE 43 minimum {IR_MIN_MOHM:g} MΩ.{short} Do NOT energise; "
                   "dry out or rewind and re-test.")
    else:
        band = "INTACT"
        verdict = (f"Winding INTACT — insulation {txt(r1, o1)} at 1 min and "
                   f"{txt(r3, o3)} at 3 min (IEEE 43 min {IR_MIN_MOHM:g} MΩ). "
                   "No short to frame.")
    if not o3 and (o1 or r3 < r1):
        verdict += (f" Note: IR fell from {txt(r1, o1)} to {txt(r3, o3)} between 1 and "
                    "3 min — re-test (moisture, contamination or a developing leak).")
    in_scope = p_rated_kw is None or p_rated_kw >= IEEE_43_MIN_RATED_KW
    return PiResult(
        r_1min_mohm=r1, r_10min_mohm=None, pi=None, band=band,
        test_voltage_v=PI_TEST_VOLTAGE_V, verdict=verdict,
        ieee43_in_scope=in_scope,
        scope_note="" if in_scope else (
            "Motor below the IEEE 43 §1 scope (750 W); the 5 MΩ minimum is "
            "applied as a workshop reference."),
        r_3min_mohm=r3, r_1min_over_range=o1, r_3min_over_range=o3,
        method="ir_1min_3min",
    )


def recommend_pi(tpqi_band: str, s_ra_score: Optional[float]) -> tuple[bool, str]:
    """Should the operator run PI on this motor?

    - HIGH  → strongly recommended (validate the classifier).
    - LOW with S_Ra < 40 → strongly recommended (prove insulation-side cause).
    - MED  → optional.
    - LOW with high S_Ra → optional (the resistance sub-score already found the fault).
    """
    if tpqi_band == "HIGH":
        return True, "Strongly recommended — validates the HIGH classification with an independent insulation test."
    if tpqi_band == "LOW" and s_ra_score is not None and s_ra_score < 40:
        return True, "Strongly recommended — S_Ra failed; PI can prove insulation-side cause."
    return False, "Optional. Skip to save cycle time."
