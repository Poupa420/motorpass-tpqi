"""D-90 (PART E) — Pre-test operator inspection.

Single step after the nameplate screen and BEFORE power is applied. Every
question is single-select with an explicit unknown option; nothing may be
left blank. Persisted to `inspection.json` in the motor folder alongside
`session_log.txt` and `nameplate.json`.

Question set per the remediation plan E1 (mechanical / bearings, winding
/ rewind, core / stator, starting circuit, assembly). Backward-compat
with the mid-test operator questions this module supersedes:
  * hand_spin       (was collected mid-test, now pre-test)
  * bearing_sound   (was collected mid-test, now pre-test)
  * switch_caps_freshly_serviced
  * radial_play
  * axial_play

The mapping between the old ctx-attribute names and the new inspection
schema is preserved in `LEGACY_ATTR_MAP` so historical MotorContext
readers still find the values.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime

from .config import KKTC_TZ

# ─────────────────────────────────────────────────────────────────────────────
# Question set — every entry is (key, prompt, options, default, category)
# ─────────────────────────────────────────────────────────────────────────────
INSPECTION_QUESTIONS = [
    # Category: mechanical / bearings
    ("hand_spin", "Hand spin",
        ["free", "slight_drag", "notchy", "seized", "unknown"], "unknown", "mechanical"),
    ("bearing_sound", "Bearing sound when spun",
        ["silent", "faint_rustle", "rumble", "grinding", "unknown"], "unknown", "mechanical"),
    ("radial_play", "Radial play",
        ["none", "slight", "noticeable", "unknown"], "unknown", "mechanical"),
    ("axial_play", "Axial play",
        ["none", "slight", "excessive", "unknown"], "unknown", "mechanical"),
    ("shaft_surface", "Shaft surface",
        ["clean", "scored", "corroded", "unknown"], "unknown", "mechanical"),
    ("fan_condition", "Fan condition",
        ["intact", "cracked", "missing", "unknown"], "unknown", "mechanical"),
    ("fan_cowl_airway", "Fan cowl airway",
        ["clear", "partly_blocked", "heavily_blocked", "unknown"], "unknown", "mechanical"),
    ("bearings_replaced", "Bearings replaced this service",
        ["both", "DE", "NDE", "neither", "unknown"], "unknown", "mechanical"),
    # Category: winding / rewind
    ("rewound_here", "Rewound at this workshop",
        ["yes", "no", "unknown"], "unknown", "winding"),
    ("impregnation", "Impregnation",
        ["dipped_and_baked", "dipped_only", "none", "unknown"], "unknown", "winding"),
    ("winding_visual", "Winding visual",
        ["clean", "discoloured", "scorched", "not_visible", "unknown"], "unknown", "winding"),
    ("slot_wedges", "Slot wedges",
        ["secure", "loose", "not_visible", "unknown"], "unknown", "winding"),
    ("lead_exit", "Lead exit",
        ["clean", "chafed", "taped_repair", "unknown"], "unknown", "winding"),
    ("smell_during_run", "Smell during run (fill in POST-RUN)",
        ["none", "hot_varnish", "burnt", "unknown"], "unknown", "winding"),
    # Category: core / stator
    ("lamination_visual", "Lamination visual",
        ["clean", "surface_rust", "burn_marks", "bluing", "not_visible", "unknown"], "unknown", "core"),
    ("burnout_oven_used", "Burnout oven used",
        ["yes", "no", "unknown"], "unknown", "core"),
    ("air_gap_feeler_check", "Air gap feeler check",
        ["uniform", "eccentric", "not_checked", "unknown"], "unknown", "core"),
    # Category: starting circuit
    ("topology", "Topology",
        ["PSC", "cap_start", "cap_start_cap_run", "split_phase", "unknown"], "unknown", "starting"),
    ("run_capacitor_replaced", "Run capacitor replaced",
        ["yes", "no", "n_a", "unknown"], "unknown", "starting"),
    ("start_capacitor_replaced", "Start capacitor replaced",
        ["yes", "no", "n_a", "unknown"], "unknown", "starting"),
    ("centrifugal_switch_click", "Centrifugal switch audible click on de-energise",
        ["yes", "no", "n_a", "unknown"], "unknown", "starting"),
    # Numeric: run cap measured µF (separate numeric entry — persisted alongside)
    # Category: assembly
    ("end_cap_seating", "End cap seating",
        ["flush", "visible_gap", "unknown"], "unknown", "assembly"),
    ("terminal_box_gasket", "Terminal box gasket",
        ["present", "missing", "damaged", "unknown"], "unknown", "assembly"),
    ("mounting_feet", "Mounting feet",
        ["flat", "bent", "cracked", "unknown"], "unknown", "assembly"),
]

# Numeric entries collected alongside the categorical answers.
NUMERIC_FIELDS = [
    ("run_cap_measured_uf", "Capacitor measured µF (start cap if cap-start)", "µF"),
    ("nameplate_run_cap_uf", "Capacitor nameplate µF, same cap (for delta)", "µF"),
]

# Map new inspection keys → legacy ctx attribute names still consumed by
# diagnostics.build_primitives. Keep in sync until PART Q deletes the
# legacy access paths.
LEGACY_ATTR_MAP = {
    "hand_spin": "hand_spin",
    "bearing_sound": "bearing_sound",
    "radial_play": "radial_play",
    "axial_play": "axial_play",
    "centrifugal_switch_click": "switch_caps_freshly_serviced",
}

# Per-question value translation to the vocabulary the diagnostics engine
# recognises (see app/diagnostics.py DiagnosticPrimitives comments). Kept
# here so INSPECTION_QUESTIONS remains the sole source of operator-facing
# labels while diagnostics rules continue to match on their historical tokens.
# Any inspection value not in this map is passed through unchanged.
LEGACY_VALUE_MAP: dict[str, dict[str, str]] = {
    "hand_spin": {
        # D-175: "slight_drag" passes through (no rule matches it). It was mapped
        # to "grinding", which fired worn-bearing evidence the operator never gave.
        "free": "smooth", "slight_drag": "slight_drag", "notchy": "grinding",
        "seized": "bent", "unknown": "not_checked",
    },
    "bearing_sound": {
        # D-191: "faint_rustle" passes through — it was mapped to "quiet",
        # which VETOES worn bearings; the operator reported a mild sound.
        "silent": "quiet", "faint_rustle": "faint_rustle", "rumble": "rumble",
        "grinding": "grind", "unknown": "not_checked",
    },
    "radial_play": {
        "none": "no", "slight": "slight", "noticeable": "yes",   # D-191: slight ≠ none
        "unknown": "not_checked",
    },
    "axial_play": {
        "none": "no", "slight": "slight", "excessive": "yes",    # D-191: slight ≠ none
        "unknown": "not_checked",
    },
    "centrifugal_switch_click": {
        "yes": "yes", "no": "no", "n_a": "unknown", "unknown": "not_checked",
    },
}


@dataclass
class InspectionResult:
    """One inspection captured per motor. Persisted to inspection.json."""
    motor_id: str
    operator_id: str
    dated: str
    answers: dict          # {question_key: chosen_option}
    numeric: dict          # {numeric_key: float}
    # Derived
    run_cap_delta_pct: float | None = None
    all_answered: bool = False
    unanswered_keys: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def build_default_answers() -> dict:
    """Return the default answer dict — every question set to its default."""
    return {q[0]: q[3] for q in INSPECTION_QUESTIONS}


def _validate(answers: dict) -> tuple[bool, list]:
    """Return (all_answered, list_of_unanswered_keys). 'unknown' is a valid
    answer — the mandate is 'nothing left blank', not 'nothing unknown'."""
    unanswered = []
    for key, _prompt, _options, _default, _cat in INSPECTION_QUESTIONS:
        val = answers.get(key)
        if val is None or val == "":
            unanswered.append(key)
    return len(unanswered) == 0, unanswered


def compute_run_cap_delta_pct(nameplate_uf: float | None,
                                measured_uf: float | None) -> float | None:
    """(measured − nameplate) / nameplate · 100. Same convention as the
    existing DiagnosticPrimitives.cap_delta_run_pct field."""
    if nameplate_uf is None or measured_uf is None or nameplate_uf == 0:
        return None
    return round(100.0 * (measured_uf - nameplate_uf) / nameplate_uf, 2)


def build_inspection(motor_id: str, operator_id: str,
                      answers: dict, numeric: dict | None = None,
                      ) -> InspectionResult:
    """Assemble the InspectionResult, running the completeness check +
    the numeric derivations."""
    numeric = numeric or {}
    ok, unanswered = _validate(answers)
    delta = compute_run_cap_delta_pct(
        numeric.get("nameplate_run_cap_uf"),
        numeric.get("run_cap_measured_uf"),
    )
    return InspectionResult(
        motor_id=motor_id,
        operator_id=operator_id,
        dated=datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
        answers=answers,
        numeric=numeric,
        run_cap_delta_pct=delta,
        all_answered=ok,
        unanswered_keys=unanswered,
    )


def to_ctx_dict(result: InspectionResult) -> dict:
    """Emit the subset of inspection answers that MotorContext still reads
    under its legacy attribute names — used to backfill ctx.hand_spin,
    ctx.bearing_sound, etc. from a persisted inspection.json.

    Values are translated through LEGACY_VALUE_MAP so the diagnostics rules
    (which match on the historical vocabulary like `smooth`/`grinding` for
    hand_spin) keep working while the operator-facing labels stay unified
    under INSPECTION_QUESTIONS."""
    out = {}
    for new_key, old_attr in LEGACY_ATTR_MAP.items():
        if new_key not in result.answers:
            continue
        val = result.answers[new_key]
        translator = LEGACY_VALUE_MAP.get(new_key)
        if translator is not None:
            val = translator.get(val, val)
        out[old_attr] = val
    return out
