"""Three-Proxy Quality Index (TPQI).

Report Eq 4.18–4.22 with the D-01 anchoring (nameplate + caliper physics).

All maths is pure Python — no dependency on numpy so this module is safe to
import from unit tests without a GUI runtime.

Related module: app.diagnostics (D-37). TPQI is a 3-proxy SCREENING INDEX
that gives a LOW / MED / HIGH band from R, I_NL, and cold-start PF. It
answers "did this rewind score badly?" but never "why?". diagnostics.py
runs alongside TPQI with a rule-based fault library (10 signatures after
D-40) and answers the "why" — matched-symptom weighted scoring, ordinal
confidence, not a calibrated probability. Neither module supersedes the
other; they answer different questions. See DEVIATIONS_LOG D-35b + D-37
for the audit that led to keeping both.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite, pi

import icontract

from .config import (
    BAND_LOW_MAX,
    BAND_MED_MAX,
    TPQI_TARGETS,
    VETO_SUB_SCORE,
    W_IC,
    W_PF,
    W_RA,
)

# D-42: veto retired. VETO_SUB_SCORE retained ONLY as VETO_ADVISORY_THRESHOLD
# for the UX-side advisory panel that flags weak signals without corrupting
# the score. See DEVIATIONS_LOG D-42.
VETO_ADVISORY_THRESHOLD = VETO_SUB_SCORE   # 20.0
VETO_ADVISORY_RED_THRESHOLD = 5.0          # sub-score < 5 → red-level advisory

# Copper resistivity at 20 °C (Ω·m) — report Eq 2.2
RHO_CU_20C = 1.724e-8

# Copper inferred zero-resistance temperature (°C) — used by the IEEE 112
# exact resistance-to-temperature correction:
#     R_2 = R_1 · (T_2 + T_k) / (T_1 + T_k)
# where T_k = 234.5 for copper (standard, per IEEE 114-2010 §5.1.5.1.1 Eq (3)).
COPPER_T_K = 234.5


@icontract.require(lambda r_measured_ohm: isfinite(r_measured_ohm) and r_measured_ohm > 0)
@icontract.require(lambda t_measured_c: isfinite(t_measured_c) and t_measured_c > -COPPER_T_K,
                    "T must be finite and above copper's absolute-zero pole (-234.5 °C)")
@icontract.require(lambda t_ref_c: isfinite(t_ref_c) and t_ref_c > -COPPER_T_K)
@icontract.ensure(lambda result: result > 0, "R after correction must be positive")
def r_correct_to_ref_temp(r_measured_ohm: float,
                            t_measured_c: float,
                            t_ref_c: float = 20.0) -> float:
    """Corrects a resistance measurement from its ambient at the time of
    measurement to a reference temperature, using the IEEE 112 exact
    formula for copper:

        R_ref = R_meas · (T_ref + 234.5) / (T_meas + 234.5)

    Standard reference is 20 °C (matches R_nominal empirical fit and
    r_nominal_from_caliper output). For a workshop at 25 °C this correction
    is ~2 %; it becomes significant for hot-winding readings taken after
    the motor has been running."""
    return r_measured_ohm * (t_ref_c + COPPER_T_K) / (t_measured_c + COPPER_T_K)


# ─────────────────────────────────────────────────────────────────────────────
# Sub-scores
# ─────────────────────────────────────────────────────────────────────────────
def _triangular_score(actual: float, target: float, tol: float) -> float:
    """0–100 score that peaks at `target` and drops linearly to 0 at ±3·tol.

    Returns 100 at |Δ| ≤ tol, falling linearly to 0 at |Δ| ≥ 3·tol.
    """
    if tol <= 0:
        raise ValueError("tol must be positive")
    d = abs(actual - target)
    if d <= tol:
        return 100.0
    if d >= 3 * tol:
        return 0.0
    # D-113 Block 5 (CrossHair finding tpqi.py:106/118): clamp to [0, 100]
    # to defeat floating-point roundoff that can produce -1e-14 for actual
    # values just barely inside the linear-decay band.
    raw = 100.0 * (1.0 - (d - tol) / (2 * tol))
    return max(0.0, min(100.0, raw))


@icontract.require(lambda r_nominal_ohm: r_nominal_ohm == r_nominal_ohm and r_nominal_ohm > 0,
                    "R_nominal must be positive (operator/lookup)")
def score_ra(r_meas_ohm: float, r_nominal_ohm: float) -> float:
    """S_Ra — resistance sub-score. Higher = closer to nameplate physics.
    D-113 Item 1: NaN R_meas (dead R-test) → NaN score, per R3."""
    from math import isnan
    if isnan(r_meas_ohm):
        return float("nan")
    if not (r_meas_ohm > 0):
        raise ValueError(f"R_meas must be positive; got {r_meas_ohm}")
    ratio = r_meas_ohm / r_nominal_ohm
    return _triangular_score(ratio,
                             TPQI_TARGETS["R_ratio_target"],
                             TPQI_TARGETS["R_ratio_tol"])


@icontract.require(lambda i_fl_a: i_fl_a == i_fl_a and i_fl_a > 0,
                    "I_FL must be positive (nameplate)")
def score_ic(i_nl_a: float, i_fl_a: float) -> float:
    """S_Ic — no-load current sub-score.
    D-113 Item 1: NaN I_NL (dead PZEM) → NaN score, per R3."""
    from math import isnan
    if isnan(i_nl_a):
        return float("nan")
    if i_nl_a < 0:
        raise ValueError(f"I_NL cannot be negative; got {i_nl_a}")
    ratio = i_nl_a / i_fl_a
    return _triangular_score(ratio,
                             TPQI_TARGETS["I_ratio_target"],
                             TPQI_TARGETS["I_ratio_tol"])


def score_pf(pf_steady_state: float) -> float:
    """S_PF — cold-start power-factor sub-score at t≈5 s.

    D-113 Item 1: NaN input (PZEM dead) propagates as NaN per R3."""
    from math import isfinite, isnan
    if isnan(pf_steady_state):
        return float("nan")
    if not (isfinite(pf_steady_state) and 0 <= pf_steady_state <= 1.05):
        raise ValueError(
            f"PF must be finite in [0, 1.05]; got {pf_steady_state}")
    return _triangular_score(pf_steady_state,
                             TPQI_TARGETS["PF_target"],
                             TPQI_TARGETS["PF_tol"])


# ─────────────────────────────────────────────────────────────────────────────
# R_nominal from caliper wire gauge (report Eq 2.2)
# ─────────────────────────────────────────────────────────────────────────────
def r_nominal_from_caliper(wire_diameter_mm: float,
                            mean_turn_length_m: float,
                            n_turns_est: int,
                            rho_ohm_m: float = RHO_CU_20C) -> float:
    """R = 4·ρ·L / (π·d²).

    L = n_turns_est · mean_turn_length_m. For SP main+aux windings the operator
    supplies the *effective* n_turns_est (or falls back to the empirical fit).
    """
    if wire_diameter_mm <= 0 or mean_turn_length_m <= 0 or n_turns_est <= 0:
        raise ValueError("wire_diameter, mean_turn_length, n_turns must all be > 0")
    d_m = wire_diameter_mm * 1e-3
    L_m = mean_turn_length_m * n_turns_est
    return 4.0 * rho_ohm_m * L_m / (pi * d_m * d_m)


# ─────────────────────────────────────────────────────────────────────────────
# R_nominal lookup for single-phase capacitor-run pump motors, main winding,
# at 20 °C, 230 V class.
#
# SOURCES (D-30 audit compliant — every entry cited):
#
#   [X] Xinnuomotor "Single Phase Motor Winding Resistance Chart" —
#       https://www.xinnuomotor.com/single-phase-motor-winding-resistance-chart
#       Verified by WebFetch on 2026-07-26. Chart 1 (2-wire) and Chart 2
#       (3-wire, BL-YL = main winding) gave these direct entries:
#         0.75 kW → 2.5-2.7 Ω (2-wire) / 2.7 Ω (3-wire main)   → 2.60 Ω
#         1.00 kW → 2.0-2.1 Ω (2-wire)                          → 2.05 Ω
#         1.10 kW → 2.2 Ω (3-wire main)                         → 2.20 Ω
#         1.50 kW → 1.5 Ω (3-wire main)                         → 1.50 Ω  [†]
#         2.20 kW → 1.1 Ω (3-wire main)                         → 1.10 Ω
#
#   [B] Bench measurement in this project (2026-07-24):
#         1.50 kW → 2.00 Ω (GAMAK MS2D 90 S 2C, multimeter cold, main winding)
#         [†] Manufacturer variance: Xinnuo 1.5 Ω vs GAMAK 2.0 Ω = ~30 %.
#             Both entered as separate anchor points; interpolation uses
#             their mean (1.75 Ω) as the representative 1.50 kW value.
#
#   [E] Extrapolated (below 0.75 kW and above 2.2 kW):
#         Fit to X + B via `R = k / P^n` gave n ≈ 0.82; extrapolated points
#         are marked with wider uncertainty bands.
#
# Interpolation: piecewise-linear between adjacent entries. Extrapolation
# beyond the endpoint entries uses the k/P^0.82 relation but with a
# WIDER uncertainty band (see `r_nominal_empirical_range()`).
# ─────────────────────────────────────────────────────────────────────────────
SP_R_NOMINAL_LOOKUP = [
    # (P_kW, R_ohm, uncertainty_pct, source_tag)
    (0.37,  5.20, 40.0, "E — extrapolated from 0.75 kW anchor via k/P^0.82"),
    (0.55,  3.60, 35.0, "E — extrapolated from 0.75 kW anchor via k/P^0.82"),
    (0.75,  2.60, 15.0, "X — Xinnuomotor chart (2-wire 2.5-2.7 / 3-wire main 2.7)"),
    (1.00,  2.05, 15.0, "X — Xinnuomotor chart (2-wire 2.0-2.1)"),
    (1.10,  2.20, 15.0, "X — Xinnuomotor chart (3-wire main)"),
    (1.50,  1.75, 30.0, "X+B — mean of Xinnuo 1.5 Ω & GAMAK bench 2.0 Ω"),
    (2.20,  1.10, 15.0, "X — Xinnuomotor chart (3-wire main)"),
    (3.00,  0.85, 35.0, "E — extrapolated from 2.2 kW anchor via k/P^0.82"),
]


def _interpolate_lookup(p_rated_kw: float) -> tuple[float, float, str]:
    """Piecewise-linear interpolation in SP_R_NOMINAL_LOOKUP.
    Returns (R_ohm, uncertainty_pct, source_tag_string)."""
    # D-145: an exact table rating IS that entry (its own value, uncertainty
    # and source) — the endpoint branches below used to catch 0.37 / 3.0 kW
    # as "below smallest / above largest" with uncertainty widened +10 pts.
    for row in SP_R_NOMINAL_LOOKUP:
        if abs(p_rated_kw - row[0]) < 1e-9:
            return row[1], row[2], row[3]
    if p_rated_kw <= SP_R_NOMINAL_LOOKUP[0][0]:
        row = SP_R_NOMINAL_LOOKUP[0]
        return row[1], row[2] + 10.0, f"below smallest entry ({row[0]} kW); using it + widened uncertainty"
    if p_rated_kw >= SP_R_NOMINAL_LOOKUP[-1][0]:
        row = SP_R_NOMINAL_LOOKUP[-1]
        return row[1], row[2] + 10.0, f"above largest entry ({row[0]} kW); using it + widened uncertainty"
    for i in range(len(SP_R_NOMINAL_LOOKUP) - 1):
        p0, r0, u0, s0 = SP_R_NOMINAL_LOOKUP[i]
        p1, r1, u1, s1 = SP_R_NOMINAL_LOOKUP[i + 1]
        if p0 <= p_rated_kw <= p1:
            frac = (p_rated_kw - p0) / (p1 - p0)
            r = r0 + frac * (r1 - r0)
            u = u0 + frac * (u1 - u0)
            src = f"interpolated between {p0} kW ({s0.split(chr(8212))[0].strip()}) and {p1} kW"
            return r, u, src
    return SP_R_NOMINAL_LOOKUP[-1][1], SP_R_NOMINAL_LOOKUP[-1][2], "fallback"


def r_nominal_empirical(p_rated_kw: float) -> float:
    """Empirical R_nominal for a single-phase capacitor-run pump motor's
    MAIN winding at 20 °C, 230 V class.

    Uses a piecewise-linear interpolation across `SP_R_NOMINAL_LOOKUP`, whose
    entries are cited to Xinnuomotor + this project's own bench measurements
    (see the lookup docstring above for verbatim source URLs).

    PREFER (in order):
      1. Manufacturer datasheet R (operator types into R_nominal field)
      2. `r_nominal_from_caliper()` — physics from measured wire d + turns + L
      3. This function — fleet-averaged fallback with published-value backing
    """
    if p_rated_kw <= 0:
        raise ValueError("p_rated_kw must be > 0")
    r, _u, _src = _interpolate_lookup(p_rated_kw)
    return round(r, 3)


def r_nominal_empirical_range(p_rated_kw: float) -> tuple[float, float]:
    """Returns (low, high) uncertainty band for the empirical R_nominal at
    the given rated power. Uncertainty comes from the lookup entry (typically
    ±15 % for measured points, ±30-45 % for extrapolated / mixed-source
    points). Displayed to the operator in the nameplate placeholder so they
    know how confident to be in the auto-fill."""
    r, u_pct, _src = _interpolate_lookup(p_rated_kw)
    return round(r * (1 - u_pct / 100.0), 3), round(r * (1 + u_pct / 100.0), 3)


def r_nominal_empirical_provenance(p_rated_kw: float) -> str:
    """Returns the source-tag string for the empirical R_nominal at this power.
    Used by the UI to show WHERE the auto-filled value came from."""
    _r, _u, src = _interpolate_lookup(p_rated_kw)
    return src


# ─────────────────────────────────────────────────────────────────────────────
# Composite TPQI
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class TpqiResult:
    s_ra: float
    s_ic: float
    s_pf: float
    tpqi: float
    band: str                        # LOW / MED / HIGH
    # D-42: veto discarded. Field retained on the dataclass for backward-
    # compatibility with old JSON readers; always False under the new model.
    veto_triggered: bool
    inputs: dict
    # D-42: per-sub-score advisories (does NOT alter the score).
    # Each item: {level: "amber"|"red", sub_score: "S_Ra"|"S_Ic"|"S_PF",
    #             value: float, threshold: float, failure_modes: str,
    #             recommended_check: str, citation: str}
    advisories: list | None = None

    def __post_init__(self):
        if self.advisories is None:
            self.advisories = []

    def as_dict(self) -> dict:
        return asdict(self)


@icontract.require(lambda tpqi: 0 <= tpqi <= 100,
                    "TPQI must be in [0, 100]")
@icontract.ensure(lambda result: result in ("LOW", "MED", "HIGH"),
                    "band must be LOW/MED/HIGH")
def classify(tpqi: float) -> str:
    if tpqi <= BAND_LOW_MAX:
        return "LOW"
    if tpqi <= BAND_MED_MAX:
        return "MED"
    return "HIGH"


# ─────────────────────────────────────────────────────────────────────────────
# D-42 sub-score advisory table
#
# For each sub-score, the failure modes it actually catches (physics-cited)
# and a one-line operator check. Text surfaced verbatim in the UI advisory
# panel when the sub-score falls below VETO_ADVISORY_THRESHOLD.
#
# Citations pull directly from the D-42 physics table (see DEVIATIONS_LOG
# D-42 for the full derivation).
# ─────────────────────────────────────────────────────────────────────────────
_SUB_SCORE_META = {
    "S_Ra": {
        "failure_modes": (
            "wire cross-section mismatch, turn-count error, "
            "copper temperature correction error"
        ),
        "recommended_check": (
            "re-measure R_meas with multimeter at winding leads; "
            "verify wire diameter with caliper (D-36: verified by shop chief); "
            "cross-check r_nominal against SP_R_NOMINAL_LOOKUP class"
        ),
        "citation": "Fitzgerald 'Electric Machinery' 7th ed ch 6 §6.1",
    },
    "S_Ic": {
        "failure_modes": (
            "iron/core losses, air-gap non-uniformity, "
            "stuck centrifugal switch (start cap remains connected), "
            "run capacitor failure or drift"
        ),
        "recommended_check": (
            "measure run-cap µF with LCR meter (spec ±10 % of nameplate); "
            "visual air-gap check with feeler gauge; "
            "listen for centrifugal switch click on de-energisation"
        ),
        "citation": "Fitzgerald ch 6 §6.3; Veinott 'Fractional & Subfractional "
                     "HP Motors' ch 11-12",
    },
    "S_PF": {
        "failure_modes": (
            "start capacitor degraded, start-winding turns shorted, "
            "starting circuit topology mismatch"
        ),
        "recommended_check": (
            "measure start-cap µF (if present); "
            "megger start-winding vs ground (IEEE 43-2013); "
            "check for centrifugal switch failing to close on start"
        ),
        "citation": "Veinott ch 12; IEEE Std 43-2013 §7",
    },
}


def _build_advisories(s_ra: float, s_ic: float, s_pf: float) -> list[dict]:
    """D-42: generate per-sub-score advisories WITHOUT altering the score.
    Amber: sub-score < VETO_ADVISORY_THRESHOLD (20).
    Red:   sub-score < VETO_ADVISORY_RED_THRESHOLD (5) — probable dead
           signal, escalated for immediate operator attention."""
    out = []
    for name, val in (("S_Ra", s_ra), ("S_Ic", s_ic), ("S_PF", s_pf)):
        if val < VETO_ADVISORY_RED_THRESHOLD:
            level = "red"
        elif val < VETO_ADVISORY_THRESHOLD:
            level = "amber"
        else:
            continue
        meta = _SUB_SCORE_META[name]
        out.append({
            "level": level,
            "sub_score": name,
            "value": round(val, 1),
            "threshold": VETO_ADVISORY_THRESHOLD,
            "failure_modes": meta["failure_modes"],
            "recommended_check": meta["recommended_check"],
            "citation": meta["citation"],
        })
    return out


# D-113 Item 1: compute_tpqi now tolerates NaN in ANY input and returns
# an INSUFFICIENT_DATA-tagged TpqiResult rather than crashing. R8:
# "Never conclude from absence" — a NaN input means the sensor was dead
# for that field. score_x propagates NaN, the weighted sum becomes NaN,
# we detect it and emit a controlled result with band="INSUFFICIENT_DATA".
# Real-hardware guarantees this happens (D-94 motor #4 PZEM dead).
@icontract.require(lambda r_nominal_ohm: r_nominal_ohm == r_nominal_ohm and r_nominal_ohm > 0,
                    "R_nominal must be positive (operator or lookup, never NaN)")
@icontract.require(lambda i_fl_a: i_fl_a == i_fl_a and i_fl_a > 0,
                    "I_FL must be positive (operator or nameplate, never NaN)")
def compute_tpqi(r_meas_ohm: float, r_nominal_ohm: float,
                 i_nl_a: float, i_fl_a: float,
                 pf_steady_state: float) -> TpqiResult:
    # Fast-path: any live-hardware input NaN → controlled insufficient-data result
    from math import isnan
    if isnan(r_meas_ohm) or isnan(i_nl_a) or isnan(pf_steady_state):
        return TpqiResult(
            s_ra=float("nan"), s_ic=float("nan"), s_pf=float("nan"),
            tpqi=float("nan"), band="INSUFFICIENT_DATA",
            veto_triggered=False,
            inputs={"R_meas_ohm": r_meas_ohm, "R_nominal_ohm": r_nominal_ohm,
                    "I_NL_A": i_nl_a, "I_FL_A": i_fl_a,
                    "PF_steady_state": pf_steady_state,
                    "reason": "one or more measured inputs are NaN "
                              "(sensor dead per R3)"},
            advisories=[])
    if r_meas_ohm <= 0:
        raise ValueError(f"R_meas must be positive; got {r_meas_ohm}")
    if i_nl_a < 0:
        raise ValueError(f"I_NL cannot be negative; got {i_nl_a}")
    s_ra = score_ra(r_meas_ohm, r_nominal_ohm)
    s_ic = score_ic(i_nl_a, i_fl_a)
    s_pf = score_pf(pf_steady_state)

    # D-42: pure weighted composite. No veto branch, no soft floor, no
    # threshold inside the score. Weak-signal alerts are surfaced via the
    # advisory list below without altering the score.
    tpqi = W_RA * s_ra + W_IC * s_ic + W_PF * s_pf

    return _with_independence(TpqiResult(
        s_ra=round(s_ra, 1),
        s_ic=round(s_ic, 1),
        s_pf=round(s_pf, 1),
        tpqi=round(tpqi, 1),
        band=classify(tpqi),
        veto_triggered=False,   # D-42: retired; retained on dataclass for legacy readers
        inputs={
            "R_meas_ohm": r_meas_ohm,
            "R_nominal_ohm": r_nominal_ohm,
            "R_ratio": round(r_meas_ohm / r_nominal_ohm, 3),
            "I_NL_A": i_nl_a,
            "I_FL_A": i_fl_a,
            "I_ratio": round(i_nl_a / i_fl_a, 3),
            "PF_steady_state": pf_steady_state,
        },
        advisories=_build_advisories(s_ra, s_ic, s_pf),
    ), r_meas_ohm, r_nominal_ohm)


def r_nominal_is_same_reading(r_meas_ohm: float, r_nominal_ohm: float | None) -> bool:
    """D-190/D-198: ONE rule for "R_nominal is the R_meas reading" — used by
    the S_Ra flag and by the uncertainty propagation (fully correlated draw)."""
    return r_nominal_ohm is not None and abs(r_meas_ohm - r_nominal_ohm) <= 1e-9


def resolve_r_nominal(r_meas_ohm: float, r_nominal_ohm: float | None,
                      p_rated_kw: float | None) -> tuple[float | None, str]:
    """D-203: ONE owner (R6) of the reference resistance S_Ra compares against.
    When the operator's R_nominal is the R_meas reading itself (shop protocol,
    D-190) it is not a reference, so the D-32 class-based lookup for the rated
    power is used instead. Returns (R_nominal, source)."""
    if r_meas_ohm is not None and r_nominal_is_same_reading(r_meas_ohm, r_nominal_ohm) and p_rated_kw:
        return (r_nominal_empirical(p_rated_kw),
                f"D-32 class lookup at {p_rated_kw:g} kW ({r_nominal_empirical_provenance(p_rated_kw)}); "
                f"operator R_nominal {r_nominal_ohm:g} Ω was the R_meas reading (D-190), not a reference")
    return r_nominal_ohm, "operator / nameplate"


def _with_independence(res: "TpqiResult", r_meas_ohm: float, r_nominal_ohm: float) -> "TpqiResult":
    """D-190 (F5): S_Ra is a comparison only when R_nominal is independent of
    R_meas. Identical values (shop protocol: the operator's multimeter reading
    of the smaller winding) give S_Ra = 100 by construction — recorded in the
    inputs (tpqi.json / summary) without changing the score."""
    same = r_nominal_is_same_reading(r_meas_ohm, r_nominal_ohm)
    res.inputs["R_nominal_independent"] = not same
    if same:
        res.inputs["S_Ra_note"] = ("R_nominal is the same reading as R_meas — S_Ra = 100 by "
                                   "construction, not a comparison against an independent reference")
    return res


