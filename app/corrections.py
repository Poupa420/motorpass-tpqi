"""PZEM CT-loop correction + clamp-meter calibration (deviation D-05).

**Applied on PC only, never on the Arduino, never twice.**

Rule (from COWORK §4, refined by D-41 audit-fix #3):

    I_true = a · (I_pzem / N_loops) + b       # slope + offset (Amp)
    P_true = a · (P_pzem / N_loops)           # slope only — see below
    V, PF, Hz — NOT touched.

Why `b` is NOT applied to P:
  `b` is an Amp offset from the clamp-meter linear fit — it corrects
  a small measurement-current bias in the CT. Multiplying it by V·PF
  to convert to Watts would require KNOWING V and PF at correction time,
  which correct_power() doesn't have. Ignoring `b` in the P correction
  is dimensionally correct BUT introduces a small asymmetry: after
  correction, `P_true` and `V · I_true · PF` differ by `V · b · PF`.
  In practice `b ≈ 0` from typical clamp fits (see sanity_check thresholds)
  so the mismatch is < 0.1 W on a 1 kW load — negligible for TPQI /
  waste analysis. `sanity_check()` warns if |b| > 0.5 A so a fit that
  would actually matter would be surfaced.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from .config import (
    CAL_MIN_LOAD_SEP_A,
    CAL_MIN_POINTS,
    CLAMP_POSITIONS,
    DEFAULT_CLAMP_A,
    DEFAULT_CLAMP_B,
    DEFAULT_N_LOOPS,
    KKTC_TZ,
)


@dataclass
class CtCalibration:
    n_loops: int = DEFAULT_N_LOOPS
    a: float = DEFAULT_CLAMP_A           # slope from clamp-meter cross-check
    b: float = DEFAULT_CLAMP_B           # offset
    dated: str = ""                      # ISO 8601 KKTC
    clamp_readings: list | None = None   # list of {pzem_a, clamp_a}
    # D-116: which physical PZEM this calibration belongs to, and how the
    # points were taken. Pre-D-116 files have none of these → refused.
    unit_label: str = ""
    pzem_a_is_raw: bool | None = None    # True = PZEM value typed as displayed (N_loops · I)
    clamp_position: str = ""             # one of config.CLAMP_POSITIONS

    def __post_init__(self):
        if not self.dated:
            self.dated = datetime.now(KKTC_TZ).isoformat(timespec="seconds")
        if self.clamp_readings is None:
            self.clamp_readings = []

    def refusal_reason(self) -> Optional[str]:
        """D-116: None if this calibration may produce electrical outputs,
        else the reason it may not. The single owner of that rule (R6)."""
        if not self.unit_label.strip():
            return ("no PZEM unit label — calibration predates D-116 and belongs "
                    "to the old (burned-out) unit")
        if self.n_loops < 1:
            return f"n_loops = {self.n_loops} (must be ≥ 1)"
        if self.pzem_a_is_raw is None:
            return "pzem_a_is_raw not recorded"
        if self.clamp_position not in CLAMP_POSITIONS:
            return f"clamp_position {self.clamp_position!r} not one of {CLAMP_POSITIONS}"
        distinct: list[float] = []
        for x in sorted(r["clamp_a"] for r in (self.clamp_readings or [])):
            if not distinct or x - distinct[-1] >= CAL_MIN_LOAD_SEP_A:
                distinct.append(x)
        if len(distinct) < CAL_MIN_POINTS:
            return (f"{len(distinct)} distinct load point(s) — need ≥ {CAL_MIN_POINTS} "
                    f"clamp readings at least {CAL_MIN_LOAD_SEP_A} A apart")
        # D-130: the D-54 / D-41 sanity rules (stale > CALIB_STALE_DAYS,
        # abnormal N / slope / offset) were documented as a HOT-test gate but
        # never wired; they now refuse outputs through this single gate.
        return sanity_check(self)


def transfer_factor(history: list[dict], current: CtCalibration
                    ) -> tuple[Optional[tuple[float, float, float]], str]:
    """D-116: how to move per-motor I/P captured under `history` (the motor
    folder's calibration_used.json entries) onto `current`.

    Returns ((ratio, b_old, b_new), note) so that
        I_new = ratio·(I_csv − b_old) + b_new,   P_new = ratio·P_csv
    or (None, reason). A calibration never transfers between PZEM units or
    N_loops, nor onto a folder whose capture calibration is unknown or mixed.
    """
    why = current.refusal_reason()
    if why:
        return None, f"current calibration refused ({why})"
    if not history:
        return None, "no calibration record in this motor folder (pre-D-116)"
    if history[0].get("refused") or len({repr(h.get("calibration")) for h in history}) != 1:
        return None, "capture calibration unknown, refused, or changed mid-motor"
    old = history[0]["calibration"]
    if old["unit_label"] != current.unit_label or old["n_loops"] != current.n_loops:
        return None, (f"captured on {old['unit_label']!r} N={old['n_loops']}, current is "
                      f"{current.unit_label!r} N={current.n_loops}")
    return (current.a / old["a"], old["b"], current.b), f"rescaled {old['dated']} → {current.dated}"


def fit_unit_calibration(points: list[dict], n_loops: int, pzem_a_is_raw: bool,
                         clamp_position: str) -> tuple[float, float]:
    """D-116: fit (a, b) for I_true = a·(I_pzem_raw / N) + b from clamp points
    {pzem_a, clamp_a}, honouring how each value was read. Normalises to the
    convention fit_clamp_linear assumes (PZEM raw, clamp on one conductor)."""
    norm = [{"pzem_a": p["pzem_a"] if pzem_a_is_raw else p["pzem_a"] * n_loops,
             "clamp_a": p["clamp_a"] / n_loops if clamp_position == "around_loop_bundle"
             else p["clamp_a"],
             "n_loops": n_loops} for p in points]
    return fit_clamp_linear(norm)


def correct_current(i_pzem: float, cal: CtCalibration) -> float:
    """Return calibrated current (A)."""
    if cal.n_loops <= 0:
        raise ValueError("n_loops must be >= 1")
    return cal.a * (i_pzem / cal.n_loops) + cal.b


def correct_power(p_pzem: float, cal: CtCalibration) -> float:
    """Return calibrated real power (W). Same slope as current for consistency."""
    if cal.n_loops <= 0:
        raise ValueError("n_loops must be >= 1")
    return cal.a * (p_pzem / cal.n_loops)


def fit_clamp_linear(readings: list[dict]) -> tuple[float, float]:
    """Least-squares fit through the origin, y = a·x, where x = I_pzem/N,
    y = clamp_A (D-175, user decision: a CT has no current at zero current,
    so the model has no offset; motor #1's free intercept b = −0.06 A turned
    the idle reading into a negative current).

    `readings` : [{"pzem_a": .., "clamp_a": .., "n_loops": ..}, …]

    Returns (a, 0.0) — b is kept in the signature for the stored format.
    If <2 valid points → (1.0, 0.0), i.e. identity.
    """
    xs, ys = [], []
    for r in readings:
        n = r.get("n_loops")
        if not n:
            continue
        xs.append(r["pzem_a"] / n)
        ys.append(r["clamp_a"])
    if len(xs) < 2:
        return 1.0, 0.0
    sxx = sum(x * x for x in xs)
    sxy = sum(x * y for x, y in zip(xs, ys))
    if sxx < 1e-12:
        return 1.0, 0.0
    return sxy / sxx, 0.0


# ─────────────────────────────────────────────────────────────────────────────
# D-48 (Session 2 #8) — polynomial CT calibration for operators who capture
# multi-point cross-checks (5, 10, 20, 40, 80 A apparent).
#
# Rationale for polynomial (not cubic spline):
#   - CT calibration curves are physically MONOTONIC and NEAR-LINEAR
#     (deviation from linearity is a few percent at extremes).
#   - Cubic spline through 5 points would exactly interpolate; adds
#     no residual, gives no confidence interval, and extrapolates badly
#     if the operator later runs a test at 90 A (outside training range).
#   - numpy.polyfit at degree min(3, n_points-1) gives a controlled fit:
#     degree 3 for 5 points = 1 residual DoF, catches the S-shaped
#     saturation curve typical of low-turn-count CTs.
#   - Uses only numpy (already in requirements.txt); no scipy needed.
#
# For n<5 points (linear regime), the existing linear fit is preferred
# and is what fit_clamp_linear returns. Above 5 points, use fit_clamp_poly.
# ─────────────────────────────────────────────────────────────────────────────
def fit_clamp_poly(readings: list[dict], degree: Optional[int] = None) -> list[float]:
    """Least-squares polynomial fit y = c₀ + c₁·x + c₂·x² + …
    Returns coefficients [c₀, c₁, …] in ascending order.

    `degree` defaults to min(3, n_points-1) — cubic when you have 5+ points,
    quadratic for 4, linear for 3 or fewer.

    For n=1 → return [0, 1] (identity, matches fit_clamp_linear's fallback).
    """
    import numpy as np  # already in requirements.txt
    xs, ys = [], []
    for r in readings:
        n = r.get("n_loops")
        if not n:
            continue
        xs.append(r["pzem_a"] / n)
        ys.append(r["clamp_a"])
    if len(xs) < 2:
        return [0.0, 1.0]                     # identity
    if degree is None:
        degree = min(3, len(xs) - 1)
    # numpy.polyfit returns highest-degree-first; flip to ascending for readability.
    coefs = np.polyfit(xs, ys, degree)[::-1]
    return [float(c) for c in coefs]


def apply_poly_calibration(i_pzem_per_loop: float, coefs: list[float]) -> float:
    """Evaluate polynomial with ascending-degree coefficients."""
    v = 0.0
    for k, c in enumerate(coefs):
        v += c * (i_pzem_per_loop ** k)
    return v


def sanity_check(cal: CtCalibration) -> Optional[str]:
    """Return a warning string if calibration looks bad, else None.

    D-166 (P8) provenance of the limits:
    - a (slope): with the right N and clamp position the true ratio is 1
      within the instruments' accuracy (PZEM-004T V3.0 manual §1.2.4: 0.5 %;
      plus the clamp meter's own spec). 0.5 ≤ a ≤ 2.0 is a DERIVED
      gross-error detector: a factor of two is a wrong N (½× / 2×) or a clamp
      around the whole loop bundle instead of one conductor.
    - |b| > 0.5 A: DERIVED below (P/V·I·PF divergence > 1 % of a 1 kW input).
    - |b| > 2.0 A and 1 ≤ N ≤ 15: UNSOURCED engineering bounds.
    - age > CALIB_STALE_DAYS: UNSOURCED (no standard interval for this rig)."""
    if not 1 <= cal.n_loops <= 15:
        return f"N_loops = {cal.n_loops} outside expected range (1–15)."
    if not 0.5 <= cal.a <= 2.0:
        return f"Clamp slope a = {cal.a:.3f} looks abnormal (expect ~1.0)."
    if abs(cal.b) > 2.0:
        return f"Clamp offset b = {cal.b:.3f} A looks abnormal (expect ~0)."
    # D-41 audit-fix #3: warn if b is large enough that the I / P calibration
    # asymmetry (correct_current uses b, correct_power ignores it) becomes
    # material to downstream efficiency numbers. Threshold 0.5 A → on a
    # 1 kW motor at 230 V PF=0.85 the mismatch = 230 × 0.5 × 0.85 ≈ 98 W,
    # which is > 1 % of input. Below that it's noise.
    if abs(cal.b) > 0.5:
        return (f"Clamp offset b = {cal.b:.3f} A is large enough that P "
                f"and V·I·PF will diverge by ~{abs(cal.b) * 230.0 * 0.85:.0f} W "
                f"after correction (P ignores b — see corrections.py docstring). "
                f"Consider re-fitting the clamp calibration to a near-zero offset.")
    # D-54 (G-9): age check. Beyond CALIB_STALE_DAYS the CT + PZEM channel
    # drift accumulates to unknown levels. D-130: enforced through
    # CtCalibration.refusal_reason(), which refuses outputs when this
    # returns non-None.
    from .config import CALIB_STALE_DAYS, KKTC_TZ
    if cal.dated:
        try:
            age_days = (datetime.now(KKTC_TZ) - datetime.fromisoformat(cal.dated)).days
            if age_days > CALIB_STALE_DAYS:
                return (f"Calibration is {age_days} days old (limit "
                        f"{CALIB_STALE_DAYS}). Recalibrate before further tests.")
        except ValueError:
            pass
    return None
