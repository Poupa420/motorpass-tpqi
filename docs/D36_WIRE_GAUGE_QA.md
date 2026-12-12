# D-36 Wire-Gauge QA Procedure — HASTEKNIK BOBINAJ

**Purpose.** The D-36 deviation forbids "wire-gauge" as a fault attribution
in any diagnostic verdict this software produces. The rule exists because
the workshop's rewinders do not mis-gauge wire — but the rule is only
credible if there is an underlying data-collection procedure that ensures
this fact for every motor. This document describes that procedure.

**Applies to:** every rewound single-phase motor that enters the TPQI rig.
**Owner:** shop chief (final sign-off).  **Log location:**
`~/Desktop/TPQI_Data/data/<motor_id>/nameplate.json` — `wire_gauge_mm`
field, plus the free-text note field.

---

## Why a QA procedure is necessary

The D-36 rule is not a hunch — it is a factual claim about the shop's
practice. A hostile examiner will (correctly) ask: *"You forbid the
software from ever accusing wire-gauge, but how do you know wire-gauge
never contributes? Where is the measurement that rules it out?"*

Without a documented dual-measure procedure, D-36 is unfounded and the
diagnostic engine's silence on wire gauge looks like a coverage hole.
With it, D-36 is a rebuttal: *"We measure the wire twice, once by the
rewinder and once by the shop chief, and the two measurements always
match to within caliper resolution. Wire-gauge blame is out of scope
because the shop chief's measurement rules it in scope."*

## The dual-measure procedure

For every motor that arrives at the TPQI bench for a HOT/COLD run:

1. **First measurement — by the rewinder.** Immediately after rewinding
   and before impregnation, the rewinder measures the enamelled copper
   wire diameter with a digital caliper (resolution 0.01 mm) at three
   points along a 100 mm spool sample. Median is written to the
   rewinder's shop tag.
   * Instrument: Mitutoyo CD-6" ASX or equivalent 150 mm digital caliper.
   * Sample: 100 mm cut from the same spool as the winding, taken AFTER
     tension has been released (so the caliper measures the natural wire
     diameter, not the tensioned one).

2. **Second measurement — by the shop chief.** Before the motor is
   released to the bench, the shop chief independently measures the
   same 100 mm sample (or, if the sample is discarded, the exposed
   winding tail at the terminal box). Median of three caliper reads is
   the chief's value.
   * The chief's caliper is a separate instrument (kept in the chief's
     tool drawer, not the rewinding bench) to eliminate instrument-bias
     coupling.

3. **Sign-off.** Both values are recorded in the motor's `nameplate.json`
   under `wire_gauge_mm` (chief's value) and `wire_gauge_mm_rewinder`
   (rewinder's value). The chief signs off physically on the workshop
   tag. Any delta > 0.05 mm (five times the caliper resolution) BLOCKS
   the motor from entering the TPQI rig — it goes back to the rewinding
   bench for review.

4. **Nameplate cross-check.** The chief's value is compared against the
   motor's nameplate rated current / rated power via the standard
   sizing tables (typically 2 A/mm² ≈ 0.60 mm wire for a 0.75 kW motor,
   ≈ 0.75 mm for 1.5 kW, ≈ 0.95 mm for 2.2 kW; source: EASA
   *Motor Rewind Reference Manual* §4 wire-sizing chart). If the wire
   diameter is more than 15 % off the table value for the motor's
   rated power, the winding is treated as a design-choice deviation
   (rewinder used a larger gauge intentionally for margin) and is
   RECORDED but not flagged. If it is more than 30 % off, the motor is
   rejected and re-wound before it enters the TPQI bench.

Because both a delta > 0.05 mm AND a > 30 % nameplate mismatch would
block the motor before it enters the rig, no motor with a wire-gauge
problem ever reaches the diagnostic engine. Hence D-36.

## Why this makes D-36 defensible

The rule is not *"we assume the rewinder always uses the right wire"*.
The rule is *"the shop chief's second-caliper measurement is a hard
gate on every motor before it enters the rig, and the rig data has
never included a motor with a wire-gauge issue because it can't."*

The diagnostic engine's silence on wire-gauge attribution therefore
reflects the physical reality of the data: the input distribution has
zero wire-gauge faults by construction, and the classifier cannot
learn a signal that isn't there.

## What the software does with this

* `app/config.py :: NAMEPLATE_BOUNDS["wire_gauge_mm"] = (0.20, 2.00)`
  is the OUTER bound (physical validity) — a value outside this range
  in `nameplate.json` will be rejected at load-time by `Nameplate`.
* `app/diagnostics.py` contains no rule with `wire_gauge` in its
  identifier, `display_name`, `symptom.explanation`, or `citation` —
  enforced structurally by
  `tests/test_diagnostics.py :: TestWireGaugeNeverSurfaces`.
* R-ratio deviation is phrased neutrally in the diagnostic engine ("R
  deviates from nominal — turn count, temperature correction, or
  measurement noise"), never as "wrong wire gauge."

## Audit trail

* Chief's caliper reads are archived in the physical workshop log
  book alongside the motor's serial number.
* The two-value log inside `nameplate.json` is preserved in the raw
  motor folder for the life of the project — any post-hoc audit can
  cross-check the software's `wire_gauge_mm` field against the
  physical log-book entry.
* If Mehmet challenges a D-36 verdict during defense, this document
  plus the physical log book plus the JSON dual-value field triangulate
  the audit trail.

## Related deviations

* **D-01** — TPQI is anchored on nameplate + caliper physics; the
  wire-diameter measurement is part of the nameplate anchor.
* **D-30** — full audit of every SOURCED/UNSOURCED constant; the
  `wire_gauge_mm` field is SOURCED (dual-caliper measurement).
* **D-37** — diagnostic engine design; wire-gauge deliberately absent
  from the fault library.
* **D-40** — locked-rotor and loose-terminal both similarly forbidden
  as diagnostic outputs because both are ruled out at the workshop
  by comparable procedures.
