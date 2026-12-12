# Defense Cheatsheet — ENGI401 TPQI

Attacks and counter-arguments surfaced during development + Session 5 multi-angle review.
Updated: 2026-08-10.

---

## A. TPQI Score Attacks

**"The sub-score targets (I_ratio = 0.35) are made up."**  
Counter: Correct — they are PROVISIONAL pending fleet calibration (see D-30, D-46).
The system documents this honestly; `CLASSIFIER_MODE = "provisional"` is set until N ≥ 30.
The D-46 tightening (halved tolerances) makes the classifier *conservative*: it flags more
motors rather than less, which is the right direction for a safety-critical device.

**"The ±15% R tolerance isn't in any standard."**  
Counter: R_ratio_target = 1.00 IS sourced (IEEE Std 112 §5.7.4 resistance at 20°C reference).
The ±15% tolerance is PROVISIONAL-EMPIRICAL; the code says so explicitly. The 40%
R_nominal lookup-band uncertainty is modelled correctly via GUM rectangular distribution.

**"You use veto-on-weak-score to override the composite. That's ad-hoc."**  
Counter: D-42 retired the veto. TPQI = 0.40·S_Ra + 0.30·S_Ic + 0.30·S_PF, pure composite.
Weak sub-scores generate ADVISORY messages (D-42), not score penalties.

**"The uncertainty CI can span [0, 100] — what's the point?"**  
Counter: That only happens when R_nominal uncertainty is ≥40% (physics-fallback cells).
`band_confidence` surfaces this as "borderline: 95% CI spans LOW–HIGH" rather than hiding it.
The UI shows the CI. When fleet data narrows lookup-table bands, CI shrinks automatically.

---

## B. Diagnostic Engine Attacks

**"The fault confidences are probabilities — but they're not calibrated."**  
Counter: They are ORDINAL ranking aids, not calibrated probabilities. Every report says
"ranked by evidence weight." The 25-point reporting floor prevents low-confidence noise
from appearing. D-37 documents this explicitly.

**"T1/T2/T3 thermocouple placement is guessed, not published."**  
Counter: TC_LOCATIONS in config.py documents each probe position and flags the
T1=fan-end / T2=shaft-end heuristic as WORKSHOP-HEURISTIC (D-39 operator disclosure).
The diagnostic engine cannot be fooled into wrong conclusions solely by TC readings —
vibration and I_NL are required co-witnesses.

**"The bearing fault frequencies are above Nyquist for 2-pole motors."**  
Counter: BPFO at 2850 RPM (f_r ≈ 47.5 Hz) for a 6203 bearing is ≈ 145 Hz, well above
the 50 Hz Nyquist of the 100 Hz stream. The code documents this at D-66 and warns in the
bearing-freq UI. D-73 Option A adds a 250 Hz burst stream (Nyquist 125 Hz) that covers
4-pole BPFO. Option B (kHz stream) is deferred.

**"Wire gauge could explain the R_meas deviation — why not surface it?"**  
Counter: D-36 (permanent). HASTEKNİK BOBİNAJ never mis-gauges wire; surfacing wire-gauge
as a hypothesis is workshop-insulting and not actionable. The fault library has a
structural test (`test_no_wire_gauge_blame`) that prevents this from ever appearing.

---

## C. Pipeline Security Attacks (Session 5 audit)

**"motor_id = '../../etc/passwd' — path traversal?"**  
Counter: `_ID_RX` regex (`^\d{2}\d{2}\d{4}#\d{1,3}$`) is anchored and only allows
digits and `#`. Forward slash, dot, and every other path component are rejected at
input. Applied before any filesystem operation.

**"Malicious JSON in tpqi.json / diagnostics.json — exec injection?"**  
Counter: All JSON loading uses `json.loads()`. No `eval()`, no `pickle`, no `yaml.unsafe_load`.
All key access uses `.get(key, default)`, wrapped in `except Exception: pass` at the
UI layer.

**"Serial port injection — newline smuggled into CSV?"**  
Counter: `parse_line()` returns typed numeric objects (float, int) — raw strings never
reach `csv.writer`. The CSV writer handles quoting; a newline in a field would be quoted.
`rejected.log` uses `repr()` (`!r`) which escapes control characters.

**"BurstSample t_ms has no range check — integer overflow?"**  
Status: FIXED (Session 5). Added `0 <= t_ms <= 2**31` guard in `validator.py:164`.
Arduino millis() wraps at ~49 days; a forged negative or >2^31 value is now rejected.

---

## D. Statistical Attacks

**"258 tests but no mutation coverage — a mutant could survive."**  
Counter: mutmut 2.5.1 run against tpqi.py: 261/263 mutants killed (99.2%). Two survivors
covered by new `TestMutmutGapFill` tests (VETO_ADVISORY_RED_THRESHOLD and COPPER_T_K).

**"Hypothesis property P4 (band-shift bounded) was wrong — mixing units."**  
Counter: The original P4 added TPQI-score units (points) to ohm/amp input values — units
mismatch. Corrected in Session 5: P4 now tests the algebraically-guaranteed invariant:
`u_tpqi ≤ 7.5` → CI width ≤ 30 pts → cannot straddle both band boundaries simultaneously.

**"3360 synthetic motors — are they really diverse?"**  
Counter: 4 topologies × 7 kW classes × 2 pole counts × 4 health classes × 3 ages × 5 bearing
states = full Cartesian product. Inputs are generated with LCG determinism + instrument-spec
noise (PZEM ±0.5%, MAX6675 ±1.5%). Band agreement: healthy 100%, borderline 86%, fried 100%.

---

## E. Hardware Attacks

**"The CT is a 100A clamp with 7-8 turns — why not use a proper CT?"**  
Counter: D-05. The multi-turn loop gives a 7-8× current multiplication that brings PZEM
into its linear region for low-current motors (0.5–5A range). Clamp-meter cross-calibration
at 3+ setpoints validates the linear model. Retroactive calibration is applied to stored
CSVs (D-05 `corrections.py`).

**"The RPM is tach-based — no torque measurement, so efficiency is estimated."**  
Counter: D-01, D-06. TPQI is validated against nameplate + caliper physics, not a
dynamometer. Sub-Study B (IEEE 112 Method-B) gives pump-as-dyno efficiency for motors
with a pump attached; this is opportunistic, not universal.
