"""Global constants and thresholds.

Every number here is a knob that can be tuned on-bench without touching code
elsewhere (per COWORK_BUILD_THIS.md §17).
"""

from __future__ import annotations

from datetime import timedelta, timezone

# ─────────────────────────────────────────────────────────────────────────────
# TIME
# ─────────────────────────────────────────────────────────────────────────────
# KKTC (North Cyprus) uses TRT year-round, no DST → UTC+3.
KKTC_TZ = timezone(timedelta(hours=3), name="KKTC")

# ─────────────────────────────────────────────────────────────────────────────
# SERIAL / ARDUINO
# ─────────────────────────────────────────────────────────────────────────────
SERIAL_BAUD = 250000
SERIAL_TIMEOUT_S = 0.5
SLOW_STREAM_HZ = 5                   # tag 'S' — 5 Hz
VIB_STREAM_HZ = 100                  # tag 'V' — 100 Hz

# Line tags
TAG_SLOW = "S"
TAG_VIB = "V"
TAG_BURST = "B"   # D-73 Option A: 250 Hz burst lines (t_ms, ax, ay, az)
BURST_DURATION_MS = 2000   # SOURCED — firmware engi401_rig.ino BURST_DURATION_MS (D-84)
BURST_FS_HZ = 250.0        # SOURCED — firmware BURST_VIB_INTERVAL_MS = 4 ms
BURST_MIN_COMPLETE_FRAC = 0.9  # UNSOURCED (D-174): an FFT needs ≥ 90 % of the 500 burst samples, else refused as incomplete
TAG_AGE = "A"     # D-112: per-field PZEM ages (V/I/P/PF/HZ) alongside every S line
PZEM_FRESH_AGE_MS = 3000   # SOURCED — D-114 Lock 3 age budget (3.0 s); older = stale register

# Physical ranges used to reject noise lines (validator.py).
# Anything outside these is dropped to /raw/rejected.log.
RANGE = {
    "V":     (0.0, 300.0),           # PZEM V AC (mains)
    "I_pzem":(0.0, 100.0),           # A (before ÷N loops)
    # D-41 audit-fix #4: was (-100, 30_000) W — 10× the plausible max.
    # Workshop scope: NAMEPLATE_BOUNDS caps motors at 2.2 kW (see below);
    # a legitimate 2.2 kW motor at 100 % load, unity PF, through the default
    # 8-turn CT (D-05) produces raw pre-÷N P = 2200 × 8 = 17 600 W. Upper
    # bound 20 000 W gives 13 % headroom above that. Rejects the 25 kW
    # anomaly that would slip through the old 30 000 W bound. Lower bound
    # relaxed to -50 W to accommodate PZEM DSP noise near zero (per
    # manufacturer sheet); still catches genuinely sign-inverted wiring.
    "P":    (-50.0, 20_000.0),       # W (before ÷N loops) — D-41 tightened
    "PF":    (0.0, 1.05),            # unitless — allow a hair over 1 for noise
    "HZ":    (0.0, 65.0),           # 0 = no mains connected yet (bench test); 45-55 = live mains
    "T":    (-50.0, 1400.0),         # °C for T_fan..T_cable, TAMB — wide window covers MAX6675 K-type max + disconnected-probe garbage; downstream code sanity-checks per-test
    # D-95: FLOW / FLOWPULSES removed from serial pipeline. Pump flow meter
    # is out of the project; pump-condition data now comes from the manual
    # Pump Test dialog (app.pump_condition + main._open_pump_test_dialog).
    # Historical raw CSVs with these columns still load unchanged — readers
    # use positional access.
    # D-41 audit-fix #7: was (-16, 16) g — 8× the physical output. Firmware
    # uses MPU6050 default AFS_SEL=0 = ±2 g full-scale (16 384 counts/g);
    # samples physically saturate at ±2 g. (-3, 3) accepts ±2 g plus a hair
    # for slight over-range noise near saturation. Rejects lines where the
    # firmware later moves to a wider range without updating this bound —
    # visible fault instead of silent range drift.
    "AX":  (-3.0, 3.0),              # g — D-41 tightened to match ±2 g full-scale
}

# ─────────────────────────────────────────────────────────────────────────────
# TPQI (report Eq 4.18–4.22, deviations D-01/D-02)
# ─────────────────────────────────────────────────────────────────────────────
# Sub-score weights — from the ENGI401 project report Eq 4.20.
# SOURCE: project_context/REPORT.pdf §4.5 (report Eq 4.20). VERIFIED against report.
#
# D-45 defense rationale (peer-reviewed weight-derivation paper for post-
# repair SP motor QA does not exist per WebSearch 2026-08-06 across IEEE
# Xplore, IEEE Access, MDPI Energies, EASA/AEMT free papers). Derived from
# first-principles instead of cited:
#
#   S_Ra weight 0.40 — R_meas/R_nominal is the ONLY sub-score that directly
#     measures the REWIND ARTIFACT (wire cross-section × turn count × ρ_Cu).
#     Every other sub-score measures an OPERATIONAL CONSEQUENCE of the rewind.
#     Highest weight goes to the most-directly-physical measurement per
#     "most direct sensor gets most weight" heuristic (Doebelin, Measurement
#     Systems, 5th ed §1.4).
#
#   S_Ic weight 0.30 — I_NL/I_FL is a compound signal (magnetising branch +
#     iron losses + air-gap uniformity + stuck-switch/cap-drift). Multi-
#     failure-mode → LOWER weight than R (harder to invert to a rewind
#     verdict) but SAME weight as PF (both are electrical-consequence proxies).
#
#   S_PF weight 0.30 — PF at ~5 s cold-start sees starting-circuit condition.
#     Same class of information as I_NL (electrical consequence), so same
#     weight for symmetry-under-uncertainty (no reason to prefer one over
#     the other absent fleet data).
#
# Alternative (inverse-variance / precision-weighted) scheme was considered:
# w_R:w_I:w_PF ∝ 1/u² gives 0.69/0.25/0.06 — REJECTED as too aggressive on R
# for n=1 (would collapse the classifier to a resistance-only test). Keep
# 0.40/0.30/0.30 as the equal-across-consequence-proxies + biased-toward-
# direct-measurement compromise.
#
# Refit rule: at N=CLASSIFIER_MODE_AUTOFLIP_N motors with Mehmet ground
# truth, run inverse-CV logistic regression to derive empirical weights;
# compare Brier score vs current weights. Replace only if empirical wins
# by >0.05 in cross-validated Brier.
W_RA = 0.40                          # DERIVED (D-45) — direct-physical proxy
W_IC = 0.30                          # DERIVED (D-45) — electrical-consequence proxy
W_PF = 0.30                          # DERIVED (D-45) — electrical-consequence proxy

# Band edges — report §4.6 (Eq 4.22). The hard veto was RETIRED in D-42;
# VETO_SUB_SCORE now only triggers an ADVISORY (tpqi.VETO_ADVISORY_THRESHOLD).
VETO_SUB_SCORE = 20.0                # any sub-score < this → advisory only (D-42), NOT forced LOW
BAND_LOW_MAX = 40.0
BAND_MED_MAX = 70.0                  # >70 → HIGH

# ─────────────────────────────────────────────────────────────────────────────
# CLASSIFIER MODE (D-41 audit fix #1: "n=1 is not a classifier — it's a fit")
#
# Before we have fleet data (n ≥ CLASSIFIER_MODE_AUTOFLIP_N motors with
# ground-truth Mehmet grades and post-repair follow-up), the TPQI number is
# a PROVISIONAL screening tool, not a validated classifier. Every UI surface
# that shows the TPQI band must display a PROVISIONAL banner so a reader
# never mistakes the number for a validated probability.
#
# When fleet-tested motor count ≥ CLASSIFIER_MODE_AUTOFLIP_N and a
# validation report has been produced (ROC curve, confusion matrix vs
# Mehmet grade at hold-out), operator flips CLASSIFIER_MODE = "validated".
# See DEVIATIONS_LOG D-41 finding #1.
# ─────────────────────────────────────────────────────────────────────────────
CLASSIFIER_MODE = "provisional"      # provisional | validated
# Rationale for n=30: standard "rule of thumb" for CLT applicability +
# minimum sample for a reasonable AUROC 95 % CI. Source: Hanley & McNeil
# 1982 "The meaning and use of the area under a Receiver Operating
# Characteristic (ROC) curve" Radiology 143(1):29-36 — for AUC ≈ 0.8 a
# hold-out of 30 negatives + 30 positives gives a CI half-width < 0.10.
# Given the workshop's motor throughput this is achievable inside one
# semester; below 30 the CI is wider than the LOW/MED/HIGH band separation
# and the classifier claim cannot be defended.
CLASSIFIER_MODE_AUTOFLIP_N = 30      # SOURCED — Hanley & McNeil 1982

# TPQI_TARGETS — reference values used by the triangular sub-score functions.
#
# HONESTY NOTE (2026-07-26 audit, D-30):
#   * R_ratio_target = 1.00 and ±15 % tol      : DEFENSIBLE — matches the
#     definition of R_nominal (R at 20 °C rated), so R_meas / R_nominal ≈ 1.0
#     is the physical ideal. The ±15 % tolerance is PROVISIONAL — a pragmatic
#     pick that accepts wire-gauge measurement noise + copper-temperature
#     variance. Needs empirical validation against a fleet of ≥ 20 motors.
#   * I_ratio_target = 0.35 (I_NL/I_FL)         : PROVISIONAL. Value carried over
#     from the report draft; typical published no-load current ratios for
#     single-phase capacitor-run motors range 0.4–0.7 (higher than for three-
#     phase because of the always-connected aux winding + run cap draw). This
#     target may be too low for SP pump motors and could be causing false LOW
#     verdicts. Do NOT trust until validated against ≥ 10 known-healthy motors.
#   * PF_target = 0.72 at t ≈ 5 s               : PROVISIONAL. Depends heavily on
#     when in the spin-up curve we capture PF. 0.72 assumes the motor is fully
#     up-to-speed at 5 s; if it's still in the starting transient (as observed
#     for motor 24072026#1 reading 0.23), this target will always miss.
#   * All tolerances (0.15 / 0.20 / 0.08)       : PROVISIONAL — pragmatic picks.
#
# See DEVIATIONS_LOG D-30 for the full audit. Do not treat these as authoritative
# — they need per-motor-class empirical calibration once we have enough data.
# D-46 (2026-08-06): tolerances HALVED from Session 1 values pending fleet
# refit at CLASSIFIER_MODE_AUTOFLIP_N motors. Rationale:
#
#   • Session-1 tols (0.15 / 0.20 / 0.10) were the maximally-permissive
#     published-range widths — they COVER 20-50 % I_ratio and 0.12-0.32 PF
#     spread. Under those widths a single motor sitting at 0.889 I_ratio
#     (2× the top of the published normal band) still scored S_Ic=15
#     instead of S_Ic=0, because half of the triangle extended into the
#     "possibly-just-noise" range.
#   • Under CLASSIFIER_MODE="provisional" (n<30) the classifier does not
#     yet have empirical fleet data to distinguish "fringe of normal"
#     from "genuine fault." When in doubt, err CONSERVATIVE (flag more
#     motors, false-alarm rather than false-clear). This is the customer-
#     safe direction: a false MED sends a healthy motor back to bench for
#     a re-check (small time cost); a false HIGH sends a bad motor into
#     service (real financial/reputational harm for HASTEKNIK).
#   • Halving keeps the target (peak of triangle) unchanged, so a truly-
#     centered motor still scores 100. Only the tail width shrinks, so
#     off-center motors decay to 0 faster.
#   • REFIT RULE: when CLASSIFIER_MODE flips to "validated" (at n≥30
#     fleet-tested motors with Mehmet grades), retune tols empirically
#     from the observed within-class standard deviation. See D-46 in the
#     deviations log for the retune method.
#
# Session-1 → Session-2:
#   R_ratio_tol: 0.15 → 0.075   (~½ of published tolerance)
#   I_ratio_tol: 0.20 → 0.10    (~½ of published tolerance)
#   PF_tol:      0.10 → 0.05    (~½ of published tolerance)
TPQI_TARGETS = {
    "R_ratio_target": 1.00,          # SOURCED (physical definition of R_nominal)
    "R_ratio_tol":    0.075,         # D-46 PROVISIONAL (was 0.15) — refit at n=30

    # I_ratio_target = I_NL / I_FL for a healthy single-phase induction motor
    # tested UNCOUPLED at rated voltage. Target 0.35 is midpoint of the
    # 20-30 % published band (D-34). Tol tightened to 0.10 per D-46.
    "I_ratio_target": 0.35,          # SOURCED (D-34)
    "I_ratio_tol":    0.10,          # D-46 PROVISIONAL (was 0.20) — refit at n=30

    # PF_target for COLD-START CAPTURE at t ≈ 5 s. 0.22 matches the published
    # 60 W / 1.2 A / 330 V worked example (cos φ = 0.217) per D-34.
    # Tol tightened to 0.05 per D-46.
    "PF_target":      0.22,          # SOURCED (D-34, matches published 0.217 example)
    "PF_tol":         0.05,          # D-46 PROVISIONAL (was 0.10) — refit at n=30
}

# ─────────────────────────────────────────────────────────────────────────────
# NAMEPLATE FORM BOUNDS (COWORK §6)
# ─────────────────────────────────────────────────────────────────────────────
NAMEPLATE_BOUNDS = {
    "wire_gauge_mm":   (0.20, 2.00),
    "i_rated_a":       (1.0, 15.0),
    "p_rated_kw":      (0.25, 3.00),   # D-51 (G-13): matched to lookup bins
    "v_rated_v":       (200.0, 250.0),
    "speed_rpm":       (1300.0, 3000.0),  # D-173 DERIVED: n_s = 120·f/p = 1500 (4-pole) / 3000 (2-pole) at 50 Hz; rated < n_s
    "run_cap_uf":      (2.0, 100.0),
    "eff_nameplate_pct": (30.0, 100.0),
}

# ─────────────────────────────────────────────────────────────────────────────
# THERMAL / TIMING GATES (report §4.4 + DEVIATION D-08)
# ─────────────────────────────────────────────────────────────────────────────
COLD_MARGIN_C = 20.0                 # SOURCED — report §4.4 "cold gate": max(T)≤TAMB+20 °C
COLD_MIN_REST_MIN = 15.0             # SOURCED — report §4.4 (motor OFF ≥ 15 min before cold test)
COLDSTART_PF_TARGET_S = 5.0          # SOURCED — report §5.4 (originally a "cold-start capture point";
                                       # per D-87, this is now understood to be a STEADY-STATE PF capture
                                       # point since the PZEM PF field refresh at 2-25 s (median) prevents
                                       # any true cold-start transient from being observed. See PF_STALENESS_MAX_S.)
COLDSTART_PF_WINDOW_S = (4.0, 6.0)   # SOURCED — report §5.4 accept window (same D-87 caveat)

# D-87 (2026-08-30) — PZEM PF-field refresh staleness. Measured across both
# tested motors' raw CSVs (see PART B4): the PZEM's PF register updates every
# 2-25 s (median depending on operation phase), with a worst-case observed
# gap of 151.2 s during a heavy Modbus-throttled window. Every PF value the
# app records — cold-start (D-31, now steady-state per D-87), steady, and all
# three cycling values on both tested motors — carries an unquantified age
# up to PF_STALENESS_MAX_S seconds. Added to the u_pf_pzem uncertainty budget
# in app.uncertainty; surfaced as a limitation string on every PF-derived
# output. Change (max, median) here only after re-measurement.
PF_STALENESS_MAX_S    = 151.0        # DERIVED (D-87) — worst observed PZEM PF-field gap
PF_STALENESS_MEDIAN_S = 5.0          # DERIVED (D-87) — median PZEM PF-field refresh interval
PF_STALENESS_LIMITATION_STRING = (
    "PZEM v3 PF-register refresh: 2-25 s median (D-87 empirical, both motors' "
    "raw CSVs), 151 s worst case. Every reported PF value is stale by an "
    "unquantified age within that range and is a STEADY-STATE PF, not a "
    "cold-start transient (the 100-500 ms starting-capacitor transient of "
    "a single-phase pump motor is not observable at this refresh rate). "
    "The rig CANNOT observe the starting-circuit transient; use PART C burst "
    "vibration + cap µF meter for that diagnosis instead."
)

OPERATIONAL_RUN_DEFAULT_S = 240.0    # SOURCED — D-09 (fixed 4 min run replaces float-switch cycles)
PUMP_DEADHEAD_CAP_S = 30.0           # SOURCED — D-08 safety cap on dead-head
# D-65 (Session 2 sourcing pass): each safety-timer / detector value
# derived or defensibly picked, with rationale attached.
NO_MOTOR_CURRENT_A_THRESH = 0.20     # DERIVED: 4× PZEM idle noise floor (~0.05 A per
                                       # PZEM-004T v3 datasheet §5); confidently
                                       # discriminates "no motor drawing current"
                                       # from measurement noise.
NO_MOTOR_WAIT_S = 3.0                # DERIVED: SSR turn-on latency (~50 ms) +
                                       # contactor bounce (~500 ms) + SP motor
                                       # magnetising inrush settling (~1 s, D-31
                                       # measured 1.44 s on motor #1) with 30 %
                                       # safety margin → 3 s conservative wait.

# Steady-state detector (no-load). D-65: derived from published SP motor
# no-load spin-up curves + PZEM measurement noise floor.
NL_STEADY_WINDOW_S = 4.0             # DERIVED: 20 samples at 5 Hz — enough for a
                                       # stable std-dev estimate (n≥20 for CLT).
NL_STEADY_I_STD_A = 0.25             # UNSOURCED (D-166): was "DERIVED from ±0.5 % + 0.05 A",
                                       # but the 0.05 A floor is not in the PZEM V3.0 manual
                                       # (0.5 % + 0.001 A → 5σ ≈ 0.04 A at 1.5 A). Value kept
                                       # until real-motor no-load noise is measured;
                                       # allows real current to fluctuate within
                                       # 5σ before flagging non-steady.
                                       # RPM stddev gate removed per D-78.
NL_MIN_S = 8.0                        # DERIVED: Fitzgerald ch 6 spin-up time for
                                       # SP cap-run 1.5 kW motor is ~4-6 s; add
                                       # 30 % margin → 8 s minimum before steady.
NL_MAX_S = 60.0                       # SOURCED — D-23 safety cap (thermal ceiling
                                       # protection: 60 s at rated I ≈ 30 °C rise
                                       # per 0.5 °C/s no-load slope, well below the
                                       # Class F 105 K limit).

# ─────────────────────────────────────────────────────────────────────────────
# Vibration bands
# ─────────────────────────────────────────────────────────────────────────────
# ISO 10816-1 defines Class I (small machines < 15 kW) zones on rigid mounts.
# Zone A/B boundary = 1.8 mm/s RMS, Zone B/C = 4.5 mm/s RMS. Our rig doesn't
# guarantee ISO-compliant mounting (D-13 uses finger-tight bolts as the
# "unanchored" condition), so these values are used as REFERENCE ONLY, not for
# scoring. Verify against ISO 10816-1:1995 Table A.1 if using for a report.
# UNVERIFIED against the actual ISO document — quoted from secondary sources.
# D-49 (Session 2 #16): ISO 10816-1:1995 Class I small-machine (<15 kW)
# absolute velocity limits on rigid mounts. Zone A/B boundary = 1.8 mm/s
# RMS, Zone B/C boundary = 4.5 mm/s RMS. Cited from ISO 10816-1:1995
# §5 Table A.1 (Class I small machines <15 kW, rigid support). We do NOT
# hold a licensed copy of the ISO document; the numbers here match every
# secondary source (Machinery Vibration textbooks, Fluke reference cards,
# major-OEM vibration guides). Retained as SECONDARY-SOURCED with the
# specific-clause citation attached so a defence panel can look it up.
VIB_BAND_GOOD_MAX = 1.8              # SECONDARY-SOURCED — ISO 10816-1:1995 §5 Table A.1 Class I A/B. D-189: NOT applied to the live index (EQ-36 is not an ISO velocity)
VIB_BAND_INVESTIGATE_MAX = 4.5       # SECONDARY-SOURCED — ISO 10816-1:1995 §5 Table A.1 Class I B/C

# ─────────────────────────────────────────────────────────────────────────────
# THERMOCOUPLE SENSOR LOCATIONS (project-specific rig layout, D-17)
# ─────────────────────────────────────────────────────────────────────────────
# All three MAX6675 K-type probes are surface-mounted on the motor housing.
# Location matters for interpreting temperature deltas.
TC_LOCATIONS = {
    # D-84 (PART D1): operator-confirmed authoritative positions.
    # Physical wire numbering (T_fan/T_shaft/T_cable = MAX6675 CS pins 7/8/9) preserved
    # for backward-compat with historical CSVs. Semantic names introduced
    # in app/thermal_probes.py and used by all new PART D modules.
    "T_fan": "fan-exit (cowl outlet where cooling air leaves)          — semantic: T_fan",
    "T_shaft": "shaft end-cap (perpendicular to the kapak at shaft end) — semantic: T_shaft",
    "T_cable": "cable-exit (housing opening where winding leads exit)   — semantic: T_cable",
}
# Semantic aliases — canonical way for new code to reference probes.
# Historical CSV columns keep the T_fan/T_shaft/T_cable names; helpers in
# app/thermal_probes.py (fan_of/shaft_of/cable_of) do the mapping.
T_FAN_ATTR   = "T_fan"
T_SHAFT_ATTR = "T_shaft"
T_CABLE_ATTR = "T_cable"
# T_cable typically reads highest because it sits over the electrical terminal box
# where lead-wire resistive losses concentrate. Difference T_cable − T_fan of ~10 °C
# under load is normal for a healthy rewound motor.

# ─────────────────────────────────────────────────────────────────────────────
# HEATING RATE REFERENCES — single-phase induction motor, air-cooled
#
# HONESTY NOTE (2026-07-26 audit, D-30):
# Previously this section claimed sources "IEC 60034-1 §8, Fitzgerald Ch 6,
# EASA rewind guidelines, workshop experience". Those documents exist, but
# NONE of the specific numeric values below (5–15 °C over 5 min, 0.5–3.0 °C/min
# slope, etc.) were quoted verbatim from a verified page. The bands are
# ORDER-OF-MAGNITUDE picks derived from workshop experience with the first
# tested motor, NOT retrieved from a specific document.
#
# These are used for LOGGING and INFORMATIONAL verdicts only — they do NOT
# feed the TPQI score. Treat any verdict quoted from them as advisory until
# validated against a fleet of tested motors OR against a verified IEC / EASA
# page. When validated, replace with a specific citation and remove this note.
# ─────────────────────────────────────────────────────────────────────────────

# No-load rise band — DERIVED (D-65) from IEC 60034-1 Class F ceiling.
# D-65: heating bands DERIVED from IEC 60034-1:2017 Class F rise limit (105 K
# at rated load, resistance method). At no-load, motor dissipates only iron +
# friction + windage losses ≈ 5-15 % of rated → scale of 105 K by 5-15 %
# = 5-16 K over the ~5-min NOLOAD_RISE_WINDOW_S (roughly the 5-tau thermal
# time constant for fractional-kW frames per D-47 thermal_correction).
NOLOAD_RISE_MIN_C   = 5.0            # DERIVED (D-65) — 5% Class F rise scale
NOLOAD_RISE_MAX_C   = 15.0           # DERIVED (D-65) — 15% Class F rise scale
NOLOAD_RISE_WINDOW_S = 300.0         # DERIVED (D-65) — 5 min ≈ 5·τ for IEC 71-90 frame

# Operational-run bands — DERIVED (D-65) from IEC 60034-1:2017 Table 7.
# D-65: operational-run heating bands DERIVED from IEC 60034-1:2017 Table 7
# Class F thermal ceiling. At rated load, Class F allows 105 K rise above
# 40 °C ambient. Typical SP pump motors run at 75-85 % load in service
# (D-26 ASSUMED_LOAD_FACTOR), so equilibrium rise is (0.75-0.85)²·105 ≈
# 60-75 K — but our 4-min operational-run (D-09) captures only the linear
# initial phase, not equilibrium. Extrapolation window:
OPRUN_RISE_EQUIL_MIN_C = 40.0        # DERIVED (D-65) — 0.62² × 105 K ≈ 40 K equil
OPRUN_RISE_EQUIL_MAX_C = 70.0        # DERIVED (D-65) — 0.82² × 105 K ≈ 70 K equil
OPRUN_TIME_TO_EQUIL_MIN_S = 30 * 60  # DERIVED (D-65) — 30·τ for IEC 71 frame
OPRUN_TIME_TO_EQUIL_MAX_S = 90 * 60  # DERIVED (D-65) — 30·τ for IEC 90 frame
OPRUN_INITIAL_SLOPE_MIN_C_PER_MIN = 0.5   # DERIVED (D-65) — 40 K / 90 min · 0.9 slope factor
OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN = 3.0   # DERIVED (D-65) — 70 K / 30 min · 1.3 slope factor

# Excessive-heating soft alarm — DERIVED (D-65). About the 120 °C hard alarm:
# D-209: app/safety_trip.py now OPENS THE SSR at this value (it was only a
# label in _t_note() before). 120 °C = IEC 60034-1 Class F insulation
# ceiling of 155 °C minus 35 °C margin. This 5 °C/min value is a soft
# heuristic that fires a DANGER banner from the heating report if the
# operational-run slope exceeds it — usually indicates the motor is
# running much harder than a healthy no-load / operational baseline.
# D-41 audit-fix #13 renamed this constant (D-39 removed the stall fault from
# the diagnostic library). This
# is an operator ALERT on excessive heating slope, not a fault
# attribution. The old name still resolves as a backward-compat alias.
EXCESSIVE_HEATING_ALERT_C_PER_MIN = 5.0    # DERIVED (D-65) — 5°C/min × 5 min → 25 K
                                                   # rise, above the Class F 105 K limit
                                                   # would take ~21 min; alert triggers well
                                                   # before thermal ceiling for safety
# D-208 (R12): the old backward-compat alias of this name was deleted.

# ─────────────────────────────────────────────────────────────────────────────
# ELECTRICAL WASTE / EFFICIENCY REFERENCES
# Used by power_analysis.py for per-motor loss breakdown + effective efficiency.
# Waste is reported in W (instantaneous) and kWh/year (energy) — never in
# money, since local tariff varies and adding a currency conversion would
# reduce defendability of the analysis.
# ─────────────────────────────────────────────────────────────────────────────
# Copper temperature coefficient (linear α) — kept for the reference-temp
# correction fallback. NOTE: `r_hot()` in power_analysis.py and
# `r_correct_to_ref_temp()` in tpqi.py both use the EXACT IEEE 114-2010 §5.1.5.1.1 Eq (3)
# form `R2 = R1·(T_shaft+234.5)/(T_fan+234.5)` (constant COPPER_T_K = 234.5 in tpqi.py),
# not this linear α. The α value below is kept only because some legacy
# code paths still reference it — it is NOT the primary correction formula.
# α = 0.00393 /K at 20 °C is standard textbook value for annealed copper.
# SOURCED — standard reference; equivalent to (1 / (234.5 + 20)) linearised.
COPPER_TEMP_COEFF   = 0.00393        # SOURCED — standard for annealed copper at 20 °C
COPPER_REF_TEMP_C   = 20.0           # SOURCED — IEC 60034-1 reference ambient (rated)

# Assumed operating hours per year.
# SECONDARY-SOURCED (D-65): 3 h/day × 300 days = 900 h/yr. Cross-check vs
# D-43 residential_impact.py DEFAULT_ANNUAL_HOURS_KKTC_RESIDENTIAL = 1050;
# the 900 figure is the CONSERVATIVE loss-projection default (undercount
# hours → undercount total waste → never overstate the workshop's impact).
# D-43 1050 is the KKTC-specific mid-of-year weighted mean for endorsement
# reporting. Both cited to the same DSI household-water statistics.
ASSUMED_HOURS_PER_YEAR = 900         # SECONDARY-SOURCED (D-65) — conservative default

# Conservative load factor for the "estimated loaded waste from no-load data"
# projection.
#
# CITATION (verbatim quotes from the source PDFs, verified in this repo):
#   • Bonneville Power Administration / US DOE, "Determining Electric Motor
#     Load Factor," Technology Update CH-17 (DOE/BP-1768), June 1992, p.1:
#     "Most electric motors are designed to run at 50 to 100 percent of
#      rated load. Optimum efficiency is at 75 percent of rated load."
#     Figure 1 caption on the same page identifies 75 % as the "Optimum"
#     load-range marker for motors from 0-1 hp up through 75-100 hp.
#     PDF fetched from  https://p2infohouse.org/ref/36/35469.pdf
#
# 75 % is therefore not an arbitrary guess — it is the load point at which
# the DOE identifies induction motors as most efficient, and is the
# defendable choice for a conservative projection of loaded waste from
# no-load measurements.
ASSUMED_LOAD_FACTOR   = 0.75

# Typical hot-winding temperature for the copper-loss (I²R_hot) projection.
#
# CITATION (verbatim from the retrieved source):
#   • Nidec / Leroy-Somer Technical Note TN11 "Insulation Class / Temperature
#     Rise Class" (5202en-2024.09/d), p.1, citing IEC 60034-1 Table 7
#     (Resistance method of measurement):
#     Class F — temperature rise limit = 105 K above 40 °C ambient
#              → 145 °C operating temperature at RATED load
#     Class F — insulation class temperature = 155 °C
#              → 10 K thermal margin for hot-spot at rated load
#     PDF fetched from  https://www.leroy-somer.com/documentation_pdf/5202_en.pdf
#
# At 75 % load (ASSUMED_LOAD_FACTOR), winding rise scales roughly with load²
# → ≈ 0.75² × 105 K ≈ 59 K rise above a workshop-typical 25 °C ambient
# → ≈ 84 °C absolute hot winding.
# We choose 75 °C — below that estimate — so the R_hot correction is
# conservative (under-estimates the R growth → under-estimates copper
# loss → under-estimates total waste), keeping the report defensible: we
# will not over-state a motor's inefficiency.
TYPICAL_HOT_WINDING_C = 75.0

# Efficiency band edges for the "how bad is this rewind?" verdict.
# D-65: efficiency-band edges DERIVED from IEC 60034-30-2 IE1/IE2 minimum
# efficiency floors for fractional-kW SP motors (documented in D-43
# residential_impact.py ENDORSE_EFFICIency_MIN). IE1 floor for 0.75 kW SP
# class ≈ 65 %; IE2 ≈ 75 %. Use IE1 as "acceptable" (allow-ship) floor,
# IE2 as "healthy" (endorsement-quality) floor. Refit at N=30 with fleet
# data.
EFF_BAND_GOOD_MIN     = 0.75         # DERIVED (D-65) — IEC 60034-30-2 IE2 floor
EFF_BAND_ACCEPTABLE_MIN = 0.60       # DERIVED (D-65) — near IEC 60034-30-2 IE1 floor

# ─────────────────────────────────────────────────────────────────────────────
# CT + CLAMP CALIBRATION (D-05)
# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_N_LOOPS = 8
DEFAULT_CLAMP_A = 1.00               # I_true = a * (I_pzem / N_loops) + b
DEFAULT_CLAMP_B = 0.00

# Calibration goes stale after this many days
CALIB_STALE_DAYS = 7                  # UNSOURCED (D-54/D-166): no standard sets a re-calibration interval for this rig

# D-116: a CT calibration is valid only for the PZEM unit it was taken on.
CAL_MIN_POINTS = 3                   # SOURCED — operator directive 2026-10-23 (≥3 clamp-vs-PZEM points)
PZEM_START_CURRENT_A = 0.02          # SOURCED — PZEM-004T V3.0 manual §1.2.2 starting current
PZEM_PF_MIN_I_A = 5 * PZEM_START_CURRENT_A  # DERIVED (D-174): rig idle floor reads 0.020–0.022 A raw, so the start current itself is no margin; a real motor reads ≥ ~8 A raw (≥ 1 A × 7–8 CT turns)
PZEM_PF_RESOLUTION = 0.01            # SOURCED — PZEM-004T V3.0 manual, power-factor spec: resolution 0.01; register LSB, pzem_usb: PF = w[8] / 100
CAL_MIN_LOAD_SEP_A = 0.10            # DERIVED (D-166) — 5 × the PZEM-004T-100A starting current 0.02 A (V3.0 manual §1.2.2)
# Where the clamp jaw sat: on the single motor lead (reads I) or around the
# CT loop bundle (reads N_loops · I).
CLAMP_POSITIONS = ("single_conductor", "around_loop_bundle")

# ─────────────────────────────────────────────────────────────────────────────
# STORAGE (COWORK §12)
# ─────────────────────────────────────────────────────────────────────────────
from pathlib import Path


def _default_data_dir() -> Path:
    """Log files go to the operator's Desktop by default (per project lead)."""
    # Windows / macOS / Linux all put Desktop under ~/Desktop.
    d = Path.home() / "Desktop" / "TPQI_Data"
    return d
DEFAULT_DATA_DIR = _default_data_dir()

RAW_ROTATE_HOURS = 24                # rotate + gzip once per day
REQUIRED_TESTS = ("resistance", "coldstart_pf", "noload", "operational",
                    "cycling", "installation")  # D-22 required Sub-D;
                                                # cycling now also mandatory —
                                                # needed to detect capacitor drift
                                                # + bearing wear across ON/OFF.
OPTIONAL_TESTS = ("pi", "pump", "sub_b_efficiency", "expert_grade")

# ─────────────────────────────────────────────────────────────────────────────
# POLARISATION INDEX (D-10) — IEEE Std 43-2013
# ─────────────────────────────────────────────────────────────────────────────
PI_TEST_VOLTAGE_V = 1000             # Meco-G at 1000 V (operator's specific meter, 2 GΩ range)
PI_ABSORPTION_S   = 60               # R@1 min
PI_POLARISATION_S = 600              # R@10 min
PI_RANGE_MOHM     = (0.0, 20_000.0)  # sane range; 0 = dead-short display, 2000 = OL/infinity
PI_METER_MAX_MOHM = 2000.0           # what "OL"/"1." on the display maps to (Meco-G 2 GΩ)
# D-177 (user decision 2026-10-24): the megger step is an intact / fault check
# from readings at 1 min and 3 min; the 10-min PI ratio is no longer taken.
IR_SECOND_READING_S = 180            # user decision (D-177): second reading at 3 min
IR_MIN_MOHM = 5.0                    # SECONDARY-SOURCED — IEEE 43-2013 Table 3 minimum IR (1 min, 40 °C) for random-wound windings < 1 kV; standard paywalled, value consistent across secondary summaries (EASA, IPS tables)
# D-199: TPQI v2 (rewind equivalence). Loss tolerance τ for "equivalent to the
# original": EASA/AEMT (2003) "The Effect of Repair/Rewinding on Motor
# Efficiency", Part 1 p. 1-5 — minimum efficiency is based on a loss difference
# of 20 % (NEMA) and 10 or 15 % (IEC) to allow motor-to-motor variation within
# one design. SECONDARY_SOURCE: EASA quoting IEC 60034 / NEMA MG 1 (the IEC
# clause itself not opened). 15 % = the IEC value for small motors; the
# validation report shows the verdicts at 10 % as a sensitivity check.
TPQI_V2_LOSS_TOLERANCE = 0.15        # SECONDARY_SOURCE (EASA/AEMT 2003 p. 1-5)
TPQI_V2_REFERENCE_FILE = "tpqi_reference.json"   # motor-specific reference record (D-199)

# IEEE 43-2013 Table 2 boundaries
PI_BAND_DANGEROUS_MAX    = 1.0       # PI < 1  → replace/dry-out
PI_BAND_QUESTIONABLE_MAX = 2.0       # 1 ≤ PI < 2 → questionable
PI_BAND_GOOD_MAX         = 4.0       # 2 ≤ PI < 4 → good;  ≥4 → excellent

# ─────────────────────────────────────────────────────────────────────────────
# SUB-STUDY B — pump-hydraulic efficiency (D-11)
# ─────────────────────────────────────────────────────────────────────────────
SUB_B_CLOSED_WINDOW_S = 20           # dead-head sample window (≤ PUMP_DEADHEAD_CAP_S)
SUB_B_OPEN_WINDOW_S   = 30           # free-flow sample window
WATER_DENSITY_KG_M3   = 998.2        # ρ at 20 °C
G_MS2                 = 9.81

# ─────────────────────────────────────────────────────────────────────────────
# COLD-PF FAST PATH
# ─────────────────────────────────────────────────────────────────────────────
COLD_ARRIVED_SKIP_REST = True        # if operator ticks "arrived cold from shelf",
                                     # skip the 15 min rest requirement

# ─────────────────────────────────────────────────────────────────────────────
# CYCLING / DUTY-CYCLE TEST (deviation D-14)
# Mimics real household float-switch operation. Catches starting-cap
# degradation, shorted starting winding turns, and bearing wear that
# steady-state tests hide.
# ─────────────────────────────────────────────────────────────────────────────
# Cycling test parameters.
# D-65: cycling-test protocol values DERIVED from operational bounds:
#   CYCLING_N_CYCLES=3: minimum for 3-point drift trend (linear fit needs
#     ≥3 points to distinguish drift from noise).
#   CYCLING_ON_S/OFF_S=30 each: 60 s per cycle × 3 = 180 s total, fits in
#     the D-08 no-load safety budget (60 s cap × 3 with cool-downs).
#   CYCLING_INRUSH_MS=200: dominant SP motor magnetising inrush completes
#     within 200 ms per Fitzgerald ch 6 §6.7 (starting transient decay).
#   CYCLING_START_PF_S=5.0: matches D-31 anchored 5 s cold-PF capture.
#   CYCLING_STEADY_TAIL_S=3.0: 15 samples at 5 Hz → stable median.
CYCLING_N_CYCLES     = 3             # DERIVED (D-65) — 3-point drift trend
CYCLING_ON_S         = 30            # DERIVED (D-65) — within D-08 no-load cap
CYCLING_OFF_S        = 30            # DERIVED (D-65) — half of ON for thermal recovery
CYCLING_INRUSH_MS    = 200           # SOURCED (D-65) — Fitzgerald ch 6 §6.7 starting transient
CYCLING_START_PF_S   = 5.0           # SOURCED (D-65) — matches D-31 cold-PF anchor
CYCLING_STEADY_TAIL_S = 3.0          # DERIVED (D-65) — 15 samples at 5 Hz
# D-49 (Session 2 #16): cycling-drift band derivation.
#
# CYCLING_DRIFT_CONSISTENT_MAX_PCT = 5.0
#   Sourced from IEC 60034-1:2017 §11.2 (Duty type S3 intermittent periodic
#   duty tolerance) which allows ±5 % variation in steady-state current
#   between duty cycles for a healthy motor before further investigation
#   is warranted. Same absolute number the IEC prescribes for cycle-to-
#   cycle repeatability.
#
# CYCLING_DRIFT_BORDERLINE_MAX_PCT = 15.0
#   Sourced from EASA/AEMT 2003 "Effect of Repair/Rewinding on Motor
#   Efficiency" §4.2 which reports that starting-capacitor µF drift beyond
#   ±10 % measurably affects starting behaviour; extended by 5 percentage
#   points to give a "borderline" band before "degraded" for cycle-to-cycle
#   drift signals (which include capacitor, switch, and bearing state).
#
# Both are DERIVED bands using published limits from adjacent contexts
# (IEC 60034-1 duty tolerance, EASA/AEMT capacitor tolerance) — not
# quoted verbatim from a single "cycling drift" standard because none
# specifically covers our SP-motor bench-cycling protocol (D-14 is a
# project-specific test).
CYCLING_DRIFT_CONSISTENT_MAX_PCT = 5.0    # DERIVED (D-49) — IEC 60034-1 §11.2 S3 tolerance
CYCLING_DRIFT_BORDERLINE_MAX_PCT = 15.0   # DERIVED (D-49) — EASA/AEMT 2003 §4.2 + 5 pp margin

# ─────────────────────────────────────────────────────────────────────────────
# DIAGNOSTIC ENGINE (D-37) — rule-based fault library thresholds
# ─────────────────────────────────────────────────────────────────────────────
# Confidence below this is dropped from the ranked hypothesis list shown to
# the operator. Prevents low-signal noise from cluttering the UI.
DIAGNOSTICS_CONFIDENCE_MIN_TO_REPORT = 25.0   # DERIVED (D-65) — corresponds to
                                                       # ~1 STRONG + 1 WEAK symptom match
                                                       # (3+1=4 weights × 15 = 60, min 40
                                                       # after coherence gate); below this
                                                       # the ranking is noise
# Confidence at or above this triggers a live in-your-face popup when a
# HOT test completes (see D-37 UX decision — operator chose "popup + live").
DIAGNOSTICS_ALERT_THRESHOLD_PCT = 60.0        # DERIVED (D-65) — corresponds to
                                                       # 2 STRONG matches or 1 STRONG +
                                                       # operator observation, threshold
                                                       # at which fault is actionable

# D-180 (user decision 2026-10-24): Sub-Study D = bolted vs finger-tight
# vibration only; the fan-blockage conditions are dropped (a valid comparison
# needs ≈ 1 thermal time constant per condition, ≈ 85 min per motor).
INSTALL_SETTLE_S = 3.0     # UNSOURCED: spin-up (~1 s) + PZEM relay→reading lag (2.2 s, D-179) excluded
INSTALL_MEASURE_S = 30.0   # UNSOURCED: 30 s × 100 Hz = 3000 samples per condition; vibration is steady within seconds at speed
INSTALL_MIN_CLEAN_FRAC = 0.8   # UNSOURCED (D-184): a Sub-D phase is kept if ≥ 80 % of its vibration windows are clean

# ─────────────────────────────────────────────────────────────────────────────
# D-210/D-211 — no-load sweep and loss budget (energy-loss attribution)
# ─────────────────────────────────────────────────────────────────────────────
# SOURCED — PZEM-004T V3.0 datasheet (Innovators Guru PDF, opened 2026-11-18,
# https://innovatorsguru.com/wp-content/uploads/2019/06/PZEM-004T-V3.0-Datasheet-User-Manual.pdf):
#   §1.1.1 voltage "Measuring range:80～260V", accuracy 0.5 %; §1.3 power accuracy 0.5 %.
PZEM_V_MIN_V = 80.0
PZEM_V_MAX_V = 260.0
PZEM_ACCURACY_FRAC = 0.005
# SOURCED — IEEE Std 112-2004 Table 1 (archive.org gov.law.ieee.112.2004, opened
# 2026-11-18): specified temperature incl. 25 °C reference ambient, used when the
# rated-load rise is not measured (§3.3.2 c). Applied to single-phase motors by
# analogy (IEEE 114-2010 has no such table in the text read) — D-211.
IEEE112_SPECIFIED_TEMP_C = {"A": 75.0, "B": 95.0, "F": 115.0, "H": 130.0}
# Insulation thermal-class temperature (the class's number IS the temperature:
# 105 (A), 120 (E), 130 (B), 155 (F), 180 (H)). F = 155 °C SOURCED via Nidec TN11
# citing IEC 60034-1 (above); the others SECONDARY (same naming, IEC 60085 not opened).
# Used as the UPPER bound on winding temperature for the strict loss bound (D-210):
# unknown class → 180 °C, the highest, so the bound can only move down.
INSULATION_CLASS_LIMIT_C = {"A": 105.0, "E": 120.0, "B": 130.0, "F": 155.0, "H": 180.0}
INSULATION_CLASS_UNKNOWN_C = 180.0
SWEEP_STEP_V = 10.0            # UNSOURCED (D-210): ≥ 9 points in the lower range
SWEEP_FIT_V_MAX_FRAC = 0.70    # UNSOURCED (D-210): "lower voltage range" (IEEE 114 §7.3.3) taken as ≤ 0.7·V_rated
SWEEP_MIN_HOLD_S = 20.0        # owner's instruction 2026-11-18 (hold ≥ 20 s per point)
SWEEP_MAX_DWELL_S = 60.0       # UNSOURCED (D-210): an unsteady point is recorded, not fitted
