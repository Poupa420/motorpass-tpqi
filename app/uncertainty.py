"""GUM (Guide to the Expression of Uncertainty in Measurement) propagation
for TPQI (D-41 audit fix #18).

D-86 (2026-08-29) MC-PRIMARY POLICY — the first-order GUM propagation
implemented below fails on the triangular-score piecewise-linear kernel
in both directions: it returns u_TPQI = 0 when all sub-scores land on
plateaus (motor #1: GUM = 0.00 vs MC = 17.03), and it over-predicts
when inputs sit in the roll-off with u large enough to jitter across
plateau boundaries (symmetric case: GUM = 71.83 vs MC = 19.64). The
CI displayed to the operator and cited in every report is the MONTE
CARLO result from `propagate_tpqi_uncertainty_mc`. The GUM function
is kept for the register cross-check and reported side-by-side, per
R2 (documented result, not embarrassment).

Every TPQI number the software surfaces should carry an uncertainty band
so a reviewer can immediately see whether "63" is really 63 ± 2 or 63 ± 12.
Bands narrower than the LOW/MED/HIGH band separation (30 points) are the
only ones on which classification can be defended.

Model — first-order propagation per JCGM 100:2008 (GUM), Eq 10:

    u²(f) = Σᵢ (∂f/∂xᵢ)² · u²(xᵢ)

for f = TPQI(R_meas, R_nominal, I_NL, I_FL, PF_steady_state), where each
partial derivative is evaluated analytically or numerically (central
difference) and each u(xᵢ) is the standard uncertainty of the input:

  R_meas      — multimeter accuracy (operator's DT-830 typical ±0.5 % + 3 counts
                on 200 Ω range = ±(0.5 % + 0.15 Ω) → set u(R) = 0.010 · R + 0.05 Ω)
                SOURCE: DT-830 datasheet §3, standard low-cost multimeter class.
  R_nominal   — piecewise-linear lookup uncertainty from motor_class_lookups.py
                per-cell uncertainty (usually 15-40 %, taken as the "band" width
                divided by 4 to convert full-range → standard uncertainty
                assuming rectangular distribution — GUM §4.3.7).
  I_NL, I_FL  — PZEM v3 spec ±0.5 % of reading, ±0.05 A at low current.
                SOURCE: PZEM-004T v3.0 datasheet §5 Metering.
  PF          — PZEM v3 unspecified error band on PF register. Take ±5 %
                relative + ±0.02 abs floor as SECONDARY-SOURCED estimate
                from cross-checks against Fluke 87V during CT calibration.

Reference: JCGM 100:2008 (BIPM / ISO / IEC / OIML joint publication),
"Evaluation of measurement data — Guide to the expression of uncertainty
in measurement" — freely available at
https://www.bipm.org/en/publications/guides/gum.html.

D-41 note: this module produces a first-order estimate. Correlated
uncertainties across sub-scores (e.g. shared PZEM error affecting both
I_NL and I_FL through the same current channel) are handled by feeding
correlated inputs through the score function separately then combining
with the correlation term of GUM §5.2.2. That refinement pending; for
now the independent-sums approximation is documented as such.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite, isnan, sqrt
from typing import Callable

import icontract

from .tpqi import TpqiResult, compute_tpqi, r_nominal_is_same_reading


# ─────────────────────────────────────────────────────────────────────────────
# Input uncertainty models
#
# All picked from cited instrument datasheets. See module docstring for the
# specific document reference per line.
# ─────────────────────────────────────────────────────────────────────────────
@icontract.require(lambda r_ohm: r_ohm >= 0, "R cannot be negative")
@icontract.ensure(lambda result: result >= 0.05,
                    "must at least equal DT-830 floor")
def u_r_multimeter(r_ohm: float) -> float:
    """Standard uncertainty for a low-cost multimeter R reading (DT-830 class).
    ±0.5 % of reading + 0.05 Ω floor (3 counts on 200 Ω range).
    SOURCE: DT-830 series datasheet §3."""
    return 0.005 * abs(r_ohm) + 0.05


def u_r_nominal_from_lookup_band(band: tuple[float, float] | None,
                                    r_nominal: float) -> float:
    """Convert a lookup cell's (low, high) band → standard uncertainty using
    the GUM §4.3.7 rectangular-distribution rule: u = (high - low) / (2·√3)."""
    if band is None:
        # Physics-fallback cells have band = (v·0.6, v·1.4) → ±40 %
        return 0.40 * r_nominal / sqrt(3)
    lo, hi = band
    return (hi - lo) / (2.0 * sqrt(3))


def u_current_pzem(i_a: float, include_staleness: bool = True,
                   row_age_s: float | None = None) -> float:
    """PZEM-004T v3 current channel: ±0.5 % of reading + 0.001 A resolution
    (SOURCED, D-166: Peacefair PZEM-004T V3.0 user manual §1.2.3 resolution
    0.001 A, §1.2.4 accuracy 0.5 %; readings below the §1.2.2 starting
    current 0.02 A are not measurements. The earlier "+0.05 A floor, §5"
    is not in the manual) PLUS D-111 within-row
    staleness contribution: median |dI/dt| = 0.0318 A/s (fleet scan
    2026-09-12, n=7 812 distinct-I transitions), median I-age at row
    = I_ROW_AGE_MEDIAN_S seconds ⇒ u_stale = r·Δ/√3.

    D-113 Item 1: NaN/inf inputs occur when the PZEM is dead
    (D-94 motor #4). Return NaN cleanly per R3 — the caller filters."""
    if isnan(i_a):
        return float("nan")
    if not isfinite(i_a) or i_a < 0:
        raise ValueError(f"I must be finite and non-negative; got {i_a}")
    u_inst = 0.005 * abs(i_a) + 0.001     # D-166: manual §1.2.3/§1.2.4
    if not include_staleness:
        return u_inst
    dt = I_ROW_AGE_MEDIAN_S if row_age_s is None else row_age_s     # D-160
    u_stale = I_DRIFT_RATE_MEDIAN_A_PER_S * dt / sqrt(3)
    return sqrt(u_inst ** 2 + u_stale ** 2)


# D-111 empirical constants (2026-09-12 fleet-wide row-heterogeneity scan).
# See DEVIATIONS_LOG D-111 for the full derivation and the row-scan output.
# Median FIELD AGE within a logged row (the age of the value entering a
# cross-field product like V·I·PF at the moment the row is written).
V_ROW_AGE_MEDIAN_S    = 2.0        # motor #1 op median 1.62, noload 1.82; motor #2 higher
I_ROW_AGE_MEDIAN_S    = 1.5        # motor #1 op median 1.26, noload 1.62
PF_ROW_AGE_MEDIAN_S   = 20.0       # motor #1 op median 20.50, noload 20.28
# D-160: USB PZEM (D-156), MEASURED on the rig 2026-10-24 (1,433 frames at
# 5.0/s): the meter changes its registers every 1.2–1.4 s (change-interval
# modes 1.2 s ×113, 1.4 s ×55) and the PC reads a frame every 0.2 s. A value
# entering a row is therefore uniformly 0–1.3 s old inside the meter plus a
# 0–0.2 s frame age: median ≈ 0.65 + 0.1 = 0.75 s, the same for V, I and PF
# (one frame). Applies to motors recorded with pzem_source = "usb" only;
# archived motors keep the D-111 values above.
USB_PZEM_UPDATE_PERIOD_S = 1.3
USB_ROW_AGE_MEDIAN_S     = 0.75
# Empirical drift rates (magnitudes of |dX/dt| across steady windows).
V_DRIFT_RATE_MEDIAN_V_PER_S   = 0.0495
V_DRIFT_RATE_P95_V_PER_S      = 0.1962
I_DRIFT_RATE_MEDIAN_A_PER_S   = 0.0318
I_DRIFT_RATE_P95_A_PER_S      = 0.1117


def u_voltage_pzem(v: float, include_staleness: bool = True,
                   row_age_s: float | None = None) -> float:
    """PZEM v3 voltage channel: ±0.5 % + 0.1 V floor (PZEM-004T v3
    datasheet §5) plus D-111 within-row staleness.

    D-113 Item 1: NaN input (PZEM dead) → NaN output, per R3."""
    if isnan(v):
        return float("nan")
    if not isfinite(v) or v < 0:
        raise ValueError(f"V must be finite and non-negative; got {v}")
    u_inst = 0.005 * abs(v) + 0.1
    if not include_staleness:
        return u_inst
    dt = V_ROW_AGE_MEDIAN_S if row_age_s is None else row_age_s     # D-160
    u_stale = V_DRIFT_RATE_MEDIAN_V_PER_S * dt / sqrt(3)
    return sqrt(u_inst ** 2 + u_stale ** 2)


# D-113 Block 5 CrossHair round 2: subnormal floats (< 1e-100) trigger
# OverflowError in the sqrt(rel_var) branch. Guard against them with a
# physical-plausibility floor. V > 1e-3 V, I > 1e-6 A, PF > 1e-6 are far
# below anything the PZEM-004T can measure, so this loses zero coverage
# of real inputs.
_PHYS_FLOOR_V  = 1e-3
_PHYS_FLOOR_I  = 1e-6
_PHYS_FLOOR_PF = 1e-6


@icontract.require(lambda v: _PHYS_FLOOR_V <= v < float("inf"),
                    "V must be > 1e-3 V and finite")
@icontract.require(lambda i: _PHYS_FLOOR_I <= i < float("inf"))
@icontract.require(lambda pf: _PHYS_FLOOR_PF <= pf < float("inf"))
@icontract.ensure(lambda result: result > 0,
                    "u_P must be positive when V, I, PF above physical floor")
def u_p_from_vip(v: float, i: float, pf: float) -> float:
    """D-111 combined uncertainty for P = V·I·PF where V, I, PF are
    read from DIFFERENT PZEM registers at DIFFERENT ages within one
    logged row. First-order relative propagation:

        (u_P/P)² = (u_V/V)² + (u_I/I)² + (u_PF/PF)²

    Each u_X includes both instrument and within-row staleness terms.
    Contracts REPLACE the previous manual `raise ValueError`.
    """
    u_v = u_voltage_pzem(v)
    u_i = u_current_pzem(i)
    u_pf = u_pf_pzem(pf)
    p = v * i * pf
    rel_var = (u_v / v) ** 2 + (u_i / i) ** 2 + (u_pf / pf) ** 2
    return p * sqrt(rel_var)


# ─── D-103 (PART Q post-audit): correct PF staleness derivation ─────────────
# Prior D-87 formula was `u_stale = 0.10 · Δ_max / (2√3)`. That multiplies a
# dimensionless drift factor (0.10) by a time in seconds and treats the
# product as a PF uncertainty — DIMENSIONALLY INVALID. The correct treatment:
#
#   1. The PZEM PF register is stale by an age Δ, uniformly distributed
#      over [0, Δ_max]  (D-87 measurement: Δ_max = 5 s median, 151 s worst).
#   2. During Δ the true PF may drift at rate r (units PF/s).
#   3. The reading error PF_read − PF_true = r · Δ has units PF and is
#      distributed rectangularly over [−r·Δ_max, +r·Δ_max]  (symmetric
#      because the sign of the drift is unknown).
#   4. Rectangular u = half-width / √3 = r · Δ_max / √3   (GUM §4.3.7).
#      Note: NO extra factor of 2. Earlier /(2√3) came from confusing the
#      rectangular half-width with the mean of a one-sided distribution.
#
# The rate r is measured from real data. `scripts/measure_pf_drift_rate.py`
# scanned all 4 motors' steady-state raw CSVs (1 106 distinct-PF transitions
# on 2026-09-06) and reported:
#     median |dPF/dt| = 0.00286 PF/s
#     p95    |dPF/dt| = 0.06332 PF/s
#     max    |dPF/dt| = 1.18   PF/s  (single-sample outlier at test onset)
# The p95 rate is the defensible upper bound the register might hold under
# steady operation; the median is the typical case. Registered as EQ-32
# with all three R9 checks in `app/equation_register.py`.
#
# u_stale, with r = 0.06332 PF/s (empirical p95 upper bound) and Δ_max = 5 s
# (D-87 median staleness) ⇒ u_stale = 0.06332 · 5 / √3 = 0.183 PF? Actually
# recompute cleanly:
#   half-width = r · Δ_max = 0.06332 · 5 = 0.317 PF
#   u_stale    = 0.317 / √3 = 0.183 PF
# Even with the corrected /√3 divisor the p95×5 pairing STILL exceeds the
# old broken 0.144 — the direction of the correction is not obvious. Using
# the p95 rate × the median staleness assumes an unlucky coincidence of the
# fastest 5 % of drift events happening exactly at the median staleness age.
# That's an unrealistic "worst-of-median" combination.
#
# Defensible pairing: p95 rate × median staleness → 0.183 (upper bound)
#                     median rate × median staleness → 0.008 (typical)
#
# The DEFAULT this module ships uses r_MEDIAN × Δ_median → u_stale ≈ 0.008.
# Callers who want to see the p95-worst-case can pass
# `staleness_rate="p95"` and get the wider 0.183 figure explicitly.
#
# The direction: motor #1's OLD u_pf ≈ 0.148 (from the broken formula)
# was OVER-REPORTED relative to the honest median-rate default (u_pf ≈ 0.032)
# but UNDER-REPORTED relative to the p95-rate upper bound (u_pf ≈ 0.186).
# Neither is a rescue — see D-103 note in DEVIATIONS_LOG.
#
# Empirically-measured constants (2026-09-06 fleet scan, n = 1 106):
PF_DRIFT_RATE_MEDIAN_PF_PER_S = 0.00286
PF_DRIFT_RATE_P95_PF_PER_S    = 0.06332


def u_pf_pzem(pf: float, include_staleness: bool = True, row_age_s: float | None = None,
                staleness_rate: str = "median") -> float:
    """PF register uncertainty. Two components:

    (a) Instrument accuracy — ±5% of reading + 0.02 abs floor
        (SECONDARY-SOURCED, PZEM v3 datasheet has no PF spec; workshop
        estimate from Fluke 87V cross-checks during CT calibration D-05).

    (b) D-103 REGISTER STALENESS — dimensionally-correct derivation
        (supersedes D-87). See the module-level block above for the full
        derivation with units at every step. Empirical PF drift rate
        measured across all 4 motors' steady windows (n=1 106
        distinct-PF transitions on 2026-09-06):

            r_median = 0.00286 PF/s  (default)
            r_p95    = 0.06332 PF/s

        u_stale = r · Δ / √3  (rectangular, GUM §4.3.7)

        with Δ = PF_ROW_AGE_MEDIAN_S = 20.0 s per D-111 (row-heterogeneity
        scan 2026-09-12, motor #1 op median 20.50 s). D-87's 5.0 s was a
        SUBSET measurement; the actual age of PF at the moment it enters
        a V·I·PF product on the same logged row is 4× that. D-103's math
        form is retained; only Δ corrected.

    Args:
        pf: reading (0 ≤ pf ≤ 1.05)
        include_staleness: if False, returns instrument-only budget
        staleness_rate: "median" (default, r=0.00286) or "p95" (r=0.06332,
            defensible upper bound for a "worst-case rate over median
            staleness age" pairing).
    """
    # D-113 Item 1: NaN input (PZEM dead) → NaN output, per R3.
    if isnan(pf):
        return float("nan")
    if not (isfinite(pf) and 0 <= pf <= 1.05):
        raise ValueError(f"PF must be in [0, 1.05]; got {pf}")
    # D-166: manual §1.4.3 accuracy 1 % + §1.4.2 resolution 0.01 (was a 5 % + 0.02
    # "workshop estimate" logged as "no PF spec published" — the V3.0 manual has one)
    u_inst = 0.01 * abs(pf) + 0.01
    if not include_staleness:
        return u_inst
    # D-111 (supersedes D-103's PF_STALENESS_MEDIAN_S usage):
    # empirical median PF-age WITHIN A LOGGED ROW is ~20 s (fleet
    # row-heterogeneity scan 2026-09-12), not the 5 s that D-87
    # documented as "median staleness". The 5 s was a subset
    # measurement; 20 s is the actual age of PF at the moment it
    # enters a P = V·I·PF product. D-103's mathematical form
    # (r · Δ / √3) is retained; only the Δ value is corrected.
    if staleness_rate == "median":
        r = PF_DRIFT_RATE_MEDIAN_PF_PER_S
    elif staleness_rate == "p95":
        r = PF_DRIFT_RATE_P95_PF_PER_S
    else:
        raise ValueError(f"staleness_rate must be 'median' or 'p95', "
                          f"got {staleness_rate!r}")
    # u = r · Δ / √3  (GUM §4.3.7 rectangular half-width identity).
    # PF_ROW_AGE_MEDIAN_S is defined below (declared before use is not
    # required — Python resolves at call time, not import time).
    dt = PF_ROW_AGE_MEDIAN_S if row_age_s is None else row_age_s    # D-160
    u_stale = r * dt / sqrt(3)
    return sqrt(u_inst ** 2 + u_stale ** 2)


# ─────────────────────────────────────────────────────────────────────────────
# TPQI uncertainty propagation
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class UncertaintyResult:
    tpqi: float
    u_tpqi: float                    # standard uncertainty (k=1)
    tpqi_ci_low: float               # tpqi - 2·u  (~95 % coverage, k=2)
    tpqi_ci_high: float              # tpqi + 2·u
    display: str                     # "63 ± 6" formatted for UI
    band_confidence: str             # e.g. "MED (probably)" or "MED (borderline)"
    contributions: dict              # per-input contribution to u²
    # K7 (D-96): plateau_flag is True when all first-order partials are
    # zero → the inputs sit on a triangular-score plateau and the GUM
    # linearisation gives a degenerate u=0. Consumers should suppress the
    # ± u display and fall back to the MC empirical CI in that case.
    plateau_flag: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def _numerical_partial(f: Callable[[float], TpqiResult],
                        x: float, h: float) -> float:
    """Central-difference numerical partial ∂TPQI/∂x."""
    if h == 0:
        return 0.0
    return (f(x + h).tpqi - f(x - h).tpqi) / (2.0 * h)


def r_nominal_independence_check(
    r_meas_ohm: float, r_nominal_ohm: float,
    i_nl_a: float, i_fl_a: float, pf_steady_state: float,
    tol_frac: float = 0.30,
) -> dict:
    """K7 (D-96): probe whether the TPQI band assignment is robust to the
    lookup-derived R_nominal. Wiggle R_nominal by ±tol_frac; if the band
    changes, the score for this motor is FRAGILE to the lookup and the
    review UI should surface an amber note.

    Returns dict with:
      band_at_center          : classify(tpqi(R_nom))
      band_at_minus            : classify(tpqi(R_nom · (1-tol)))
      band_at_plus             : classify(tpqi(R_nom · (1+tol)))
      band_stable_across_span  : all three bands equal
      note                     : plain-language finding
    """
    from .tpqi import classify, compute_tpqi
    tpqi_center = compute_tpqi(r_meas_ohm, r_nominal_ohm, i_nl_a, i_fl_a, pf_steady_state).tpqi
    tpqi_minus  = compute_tpqi(r_meas_ohm, r_nominal_ohm * (1 - tol_frac),
                                 i_nl_a, i_fl_a, pf_steady_state).tpqi
    tpqi_plus   = compute_tpqi(r_meas_ohm, r_nominal_ohm * (1 + tol_frac),
                                 i_nl_a, i_fl_a, pf_steady_state).tpqi
    bands = {classify(t) for t in (tpqi_center, tpqi_minus, tpqi_plus)}
    stable = len(bands) == 1
    if stable:
        note = (f"BAND_STABLE — R_nominal ±{tol_frac*100:.0f}% keeps the "
                f"band at {classify(tpqi_center)}.")
    else:
        note = (f"BAND_FRAGILE — flipping R_nominal by ±{tol_frac*100:.0f}% "
                f"changes the band across {sorted(bands)}. The nameplate "
                "R_nominal lookup value carries the score.")
    return {
        "tpqi_center": tpqi_center,
        "tpqi_minus":  tpqi_minus,
        "tpqi_plus":   tpqi_plus,
        "band_center": classify(tpqi_center),
        "band_minus":  classify(tpqi_minus),
        "band_plus":   classify(tpqi_plus),
        "band_stable_across_span": stable,
        "note": note,
        "tol_frac": tol_frac,
    }


def propagate_tpqi_uncertainty(
    r_meas_ohm: float, r_nominal_ohm: float,
    i_nl_a: float, i_fl_a: float, pf_steady_state: float,
    u_r_meas: float | None = None,
    u_r_nominal: float | None = None,
    u_i_nl: float | None = None,
    u_i_fl: float | None = None,
    u_pf: float | None = None,
    pzem_source: str = "mega",            # D-160: "usb" → measured USB-PZEM row ages
) -> UncertaintyResult:
    """First-order GUM propagation of the input uncertainties through
    compute_tpqi(). Partial derivatives via central difference.

    Uncertainties default to the instrument-model functions above if the
    caller doesn't supply an override.
    """
    # ── Standard uncertainties on the inputs ──
    u_r_meas    = u_r_meas    if u_r_meas    is not None else u_r_multimeter(r_meas_ohm)
    u_r_nominal = u_r_nominal if u_r_nominal is not None else u_r_nominal_from_lookup_band(None, r_nominal_ohm)
    age = USB_ROW_AGE_MEDIAN_S if pzem_source == "usb" else None      # D-160
    u_i_nl      = u_i_nl      if u_i_nl      is not None else u_current_pzem(i_nl_a, row_age_s=age)
    u_i_fl      = u_i_fl      if u_i_fl      is not None else u_current_pzem(i_fl_a, row_age_s=age)
    u_pf        = u_pf        if u_pf        is not None else u_pf_pzem(pf_steady_state, row_age_s=age)

    # ── Baseline TPQI ──
    r_base = compute_tpqi(r_meas_ohm, r_nominal_ohm, i_nl_a, i_fl_a, pf_steady_state)

    # ── Numerical partials (central difference, step = uncertainty/10) ──
    def f_r_meas(x):    return compute_tpqi(x, r_nominal_ohm, i_nl_a, i_fl_a, pf_steady_state)
    def f_r_nom(x):     return compute_tpqi(r_meas_ohm, x, i_nl_a, i_fl_a, pf_steady_state)
    def f_i_nl(x):      return compute_tpqi(r_meas_ohm, r_nominal_ohm, x, i_fl_a, pf_steady_state)
    def f_i_fl(x):      return compute_tpqi(r_meas_ohm, r_nominal_ohm, i_nl_a, x, pf_steady_state)
    def f_pf(x):        return compute_tpqi(r_meas_ohm, r_nominal_ohm, i_nl_a, i_fl_a, x)

    # D-198: R_nominal that IS the R_meas reading is one input (r = 1), not two.
    same = r_nominal_is_same_reading(r_meas_ohm, r_nominal_ohm)
    if same:
        def f_r_meas(x):    return compute_tpqi(x, x, i_nl_a, i_fl_a, pf_steady_state)
    dR    = _numerical_partial(f_r_meas, r_meas_ohm, max(u_r_meas / 10.0, 1e-4))
    dRn   = 0.0 if same else _numerical_partial(f_r_nom,  r_nominal_ohm, max(u_r_nominal / 10.0, 1e-4))
    dInl  = _numerical_partial(f_i_nl,   i_nl_a, max(u_i_nl / 10.0, 1e-4))
    dIfl  = _numerical_partial(f_i_fl,   i_fl_a, max(u_i_fl / 10.0, 1e-4))
    dPf   = _numerical_partial(f_pf,     pf_steady_state, max(u_pf / 10.0, 1e-4))

    # ── Combined u² per GUM Eq 10 (independent inputs) ──
    contribs = {
        "R_meas":     (dR * u_r_meas)     ** 2,
        "R_nominal":  (dRn * u_r_nominal) ** 2,
        "I_NL":       (dInl * u_i_nl)     ** 2,
        "I_FL":       (dIfl * u_i_fl)     ** 2,
        "PF":         (dPf * u_pf)        ** 2,
    }
    u_squared = sum(contribs.values())
    u_tpqi = sqrt(u_squared)

    ci_lo = max(0.0,  r_base.tpqi - 2.0 * u_tpqi)
    ci_hi = min(100.0, r_base.tpqi + 2.0 * u_tpqi)

    # ── Band-confidence heuristic ──
    # If the 95 % CI stays entirely within one band → "definitively"
    # If it straddles a band edge → "borderline"
    from .tpqi import BAND_LOW_MAX, BAND_MED_MAX, classify
    band = classify(r_base.tpqi)
    def band_of(v):
        if v <= BAND_LOW_MAX: return "LOW"
        if v <= BAND_MED_MAX: return "MED"
        return "HIGH"
    lo_band = band_of(ci_lo)
    hi_band = band_of(ci_hi)
    if lo_band == hi_band == band:
        band_confidence = f"{band} (definitively)"
    else:
        band_confidence = f"{band} (borderline: 95 % CI spans {lo_band}–{hi_band})"

    # K7 (D-96): plateau flag — every first-order partial is zero. GUM
    # linearisation yields u = 0 as a mathematical inevitability, NOT as
    # evidence of certainty. Consumers must fall back to the MC empirical
    # CI when this flag is set.
    plateau_flag = all(abs(d) < 1e-9 for d in (dR, dRn, dInl, dIfl, dPf))

    if plateau_flag:
        display = f"{r_base.tpqi:.0f} (plateau — ± u not defensible; see MC CI)"
    else:
        display = f"{r_base.tpqi:.0f} ± {u_tpqi:.0f}"

    return UncertaintyResult(
        tpqi=round(r_base.tpqi, 1),
        u_tpqi=round(u_tpqi, 2),
        tpqi_ci_low=round(ci_lo, 1),
        tpqi_ci_high=round(ci_hi, 1),
        display=display,
        band_confidence=band_confidence,
        contributions={k: round(v, 3) for k, v in contribs.items()},
        plateau_flag=plateau_flag,
    )


# ─────────────────────────────────────────────────────────────────────────────
# D-86 (PART A completion) — Monte Carlo propagation, PRIMARY method.
#
# The TPQI score function is piecewise-linear with clipping at [0, 100]. First-
# order GUM (above) misreports uncertainty on this function: u = 0 when all
# sub-scores sit on a triangular plateau (∂S/∂x = 0), and u over-predicts when
# inputs are on the roll-off with u large enough to jitter across boundaries.
# Monte Carlo integration handles both regimes correctly because it evaluates
# the actual function on sampled inputs rather than a linear approximation.
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class UncertaintyResultMC:
    """Monte Carlo TPQI uncertainty result — the PRIMARY reported CI.

    Attributes:
        tpqi           point estimate at input means
        mean_tpqi      MC mean (may differ from tpqi due to clipping/kinks)
        u_tpqi         MC standard deviation (k=1)
        tpqi_ci95_low  MC 2.5th percentile (empirical, not tpqi − 2·u)
        tpqi_ci95_high MC 97.5th percentile
        display        "TPQI (MC) = <mean> [<ci_lo>, <ci_hi>] (95% CI, n=<N>)"
        band_confidence which of LOW/MED/HIGH the CI covers
        n_samples      MC draws
        seed           RNG seed for reproducibility
        input_dists    dict of (mean, u) per input for auditability
    """
    tpqi: float
    mean_tpqi: float
    u_tpqi: float
    tpqi_ci95_low: float
    tpqi_ci95_high: float
    display: str
    band_confidence: str
    n_samples: int
    seed: int
    input_dists: dict

    def as_dict(self) -> dict:
        return asdict(self)


def propagate_tpqi_uncertainty_mc(
    r_meas_ohm: float, r_nominal_ohm: float,
    i_nl_a: float, i_fl_a: float, pf_steady_state: float,
    u_r_meas: float | None = None,
    u_r_nominal: float | None = None,
    u_i_nl: float | None = None,
    u_i_fl: float | None = None,
    u_pf: float | None = None,
    pzem_source: str = "mega",            # D-160: "usb" → measured USB-PZEM row ages
    n_samples: int = 20000,
    seed: int = 42,
) -> UncertaintyResultMC:
    """Primary uncertainty method for TPQI — Monte Carlo integration.

    Draws n_samples independent input tuples from N(mean, u) truncated at
    the physical bounds (R ≥ 0.01, I ≥ 0, 0 ≤ PF ≤ 1), evaluates
    compute_tpqi on each, and reports the empirical mean, std, and 2.5/97.5
    percentiles. This handles the piecewise-linear score's plateau/clip
    behaviour correctly; the first-order GUM function above cannot.

    NB: the `pf_steady_state` argument was named `pf_steady_state` prior to
    D-86; the underlying compute_tpqi still accepts it as the third-from-last
    positional. See DEVIATIONS_LOG D-86 for the rename motivation and the
    PZEM PF-field staleness term added to u_pf's caller-supplied default.
    """
    import numpy as np

    # Default input uncertainties — same as the GUM path
    u_r_meas    = u_r_meas    if u_r_meas    is not None else u_r_multimeter(r_meas_ohm)
    u_r_nominal = u_r_nominal if u_r_nominal is not None else u_r_nominal_from_lookup_band(None, r_nominal_ohm)
    age = USB_ROW_AGE_MEDIAN_S if pzem_source == "usb" else None      # D-160
    u_i_nl      = u_i_nl      if u_i_nl      is not None else u_current_pzem(i_nl_a, row_age_s=age)
    u_i_fl      = u_i_fl      if u_i_fl      is not None else u_current_pzem(i_fl_a, row_age_s=age)
    u_pf        = u_pf        if u_pf        is not None else u_pf_pzem(pf_steady_state, row_age_s=age)

    same = r_nominal_is_same_reading(r_meas_ohm, r_nominal_ohm)    # D-198
    rng = np.random.default_rng(seed=seed)
    samples = np.empty(n_samples)
    for i in range(n_samples):
        rm  = float(rng.normal(r_meas_ohm,   u_r_meas))
        rn  = max(float(rng.normal(r_nominal_ohm, u_r_nominal)), 0.01)
        if same:            # D-198: one reading → one draw (rn still drawn: same RNG stream)
            rn = rm
        i_n = max(float(rng.normal(i_nl_a,   u_i_nl)), 0.0)
        i_f = max(float(rng.normal(i_fl_a,   u_i_fl)), 0.01)
        p   = min(max(float(rng.normal(pf_steady_state, u_pf)), 0.0), 1.0)
        samples[i] = compute_tpqi(rm, rn, i_n, i_f, p).tpqi

    tpqi_point = compute_tpqi(r_meas_ohm, r_nominal_ohm, i_nl_a, i_fl_a, pf_steady_state).tpqi
    mean_tpqi = float(np.mean(samples))
    std_tpqi = float(np.std(samples, ddof=1))
    ci_lo = float(np.percentile(samples, 2.5))
    ci_hi = float(np.percentile(samples, 97.5))

    from .tpqi import BAND_LOW_MAX, BAND_MED_MAX, classify
    band = classify(tpqi_point)

    def band_of(v):
        if v <= BAND_LOW_MAX: return "LOW"
        if v <= BAND_MED_MAX: return "MED"
        return "HIGH"

    lo_band = band_of(ci_lo); hi_band = band_of(ci_hi)
    if lo_band == hi_band == band:
        band_confidence = f"{band} (definitively; 95% CI within one band)"
    else:
        band_confidence = f"{band} (95% CI spans {lo_band}–{hi_band}; band assignment not defensible)"

    display = (f"TPQI = {tpqi_point:.0f}   95% CI [{ci_lo:.0f}, {ci_hi:.0f}]   "
               f"(Monte Carlo, n={n_samples})")

    return UncertaintyResultMC(
        tpqi=round(tpqi_point, 1),
        mean_tpqi=round(mean_tpqi, 2),
        u_tpqi=round(std_tpqi, 2),
        tpqi_ci95_low=round(ci_lo, 1),
        tpqi_ci95_high=round(ci_hi, 1),
        display=display,
        band_confidence=band_confidence,
        n_samples=n_samples,
        seed=seed,
        input_dists={
            "R_meas":    {"mean": r_meas_ohm,    "u": u_r_meas},
            "R_nominal": ({"same_reading_as": "R_meas"} if same
                          else {"mean": r_nominal_ohm, "u": u_r_nominal}),
            "I_NL":      {"mean": i_nl_a,        "u": u_i_nl},
            "I_FL":      {"mean": i_fl_a,        "u": u_i_fl},
            "PF":        {"mean": pf_steady_state,"u": u_pf},
        },
    )


@dataclass
class UncertaintyResultDual:
    """Side-by-side GUM and MC results — the deliverable for every scored motor.

    Per DEVIATIONS_LOG D-86: MC is the DISPLAYED CI; GUM is reported as the
    secondary method for auditability. When |GUM u − MC u| / MC u > 0.10 the
    `disagreement_flag` is set so the report notes it explicitly.
    """
    gum: UncertaintyResult
    mc: UncertaintyResultMC
    displayed_ci: tuple[float, float]     # MC (ci_lo, ci_hi)
    disagreement_flag: bool
    disagreement_note: str

    def as_dict(self) -> dict:
        return {
            "gum": self.gum.as_dict(),
            "mc": self.mc.as_dict(),
            "displayed_ci": list(self.displayed_ci),
            "disagreement_flag": self.disagreement_flag,
            "disagreement_note": self.disagreement_note,
        }


def propagate_tpqi_uncertainty_dual(
    r_meas_ohm: float, r_nominal_ohm: float,
    i_nl_a: float, i_fl_a: float, pf_steady_state: float,
    **input_u_overrides,
) -> UncertaintyResultDual:
    """Run both GUM (Eq 10) and Monte Carlo; return both, MC-primary.

    Any of `u_r_meas, u_r_nominal, u_i_nl, u_i_fl, u_pf, n_samples, seed`
    may be passed through **input_u_overrides.
    """
    n_samples = input_u_overrides.pop("n_samples", 20000)
    seed = input_u_overrides.pop("seed", 42)
    gum = propagate_tpqi_uncertainty(
        r_meas_ohm, r_nominal_ohm, i_nl_a, i_fl_a, pf_steady_state,
        **input_u_overrides,
    )
    mc = propagate_tpqi_uncertainty_mc(
        r_meas_ohm, r_nominal_ohm, i_nl_a, i_fl_a, pf_steady_state,
        n_samples=n_samples, seed=seed,
        **input_u_overrides,
    )
    if mc.u_tpqi > 0:
        rel = abs(gum.u_tpqi - mc.u_tpqi) / mc.u_tpqi
    else:
        rel = 0.0
    flag = rel > 0.10 or gum.u_tpqi == 0.0
    if gum.u_tpqi == 0.0:
        note = (f"GUM propagator degenerate (u = 0.00) — inputs on triangular "
                f"score plateau. Monte Carlo u = {mc.u_tpqi:.2f}. "
                f"CI [{mc.tpqi_ci95_low:.0f}, {mc.tpqi_ci95_high:.0f}] displayed.")
    elif flag:
        note = (f"GUM u = {gum.u_tpqi:.2f} disagrees with MC u = {mc.u_tpqi:.2f} "
                f"by {rel*100:.0f}% — likely plateau/clip nonlinearity in the "
                f"triangular kernel. MC displayed.")
    else:
        note = (f"GUM and MC agree within {rel*100:.0f}% "
                f"(GUM u = {gum.u_tpqi:.2f}; MC u = {mc.u_tpqi:.2f}). "
                f"MC displayed per D-86 policy.")
    return UncertaintyResultDual(
        gum=gum, mc=mc,
        displayed_ci=(mc.tpqi_ci95_low, mc.tpqi_ci95_high),
        disagreement_flag=flag,
        disagreement_note=note,
    )


def uncertainty_block(r_meas_ohm, r_nominal_ohm, i_nl_a, i_fl_a, pf_steady_state,
                      pzem_source: str = "mega") -> dict:
    """D-192 (M2): ONE owner for the stored TPQI uncertainty block (MC primary
    + GUM), used by the live app and historical_replay. Unscorable inputs →
    {"refused": reason} (R8), never a fabricated ± value."""
    try:
        u = propagate_tpqi_uncertainty_dual(
            r_meas_ohm=float(r_meas_ohm), r_nominal_ohm=float(r_nominal_ohm),
            i_nl_a=float(i_nl_a), i_fl_a=float(i_fl_a),
            pf_steady_state=float(pf_steady_state), pzem_source=str(pzem_source or "mega"))
    except (ValueError, TypeError, AssertionError) as e:
        return {"refused": f"uncertainty not computable: {e}"}
    if not isfinite(u.mc.u_tpqi):
        return {"refused": "uncertainty not computable: non-finite inputs"}
    return {
        "monte_carlo": {"n_samples": u.mc.n_samples, "seed": u.mc.seed,
                        "tpqi_mean": u.mc.mean_tpqi, "tpqi_ci95_low": u.mc.tpqi_ci95_low,
                        "tpqi_ci95_high": u.mc.tpqi_ci95_high, "u_tpqi_1sigma": u.mc.u_tpqi,
                        "band_confidence": u.mc.band_confidence},
        "gum": {"u_tpqi": u.gum.u_tpqi},
        "disagreement_flag": u.disagreement_flag,
        # D-198: how R_meas and R_nominal were drawn.
        "r_correlation": ("same_reading" if r_nominal_is_same_reading(float(r_meas_ohm),
                                                                        float(r_nominal_ohm))
                          else "independent"),
    }
