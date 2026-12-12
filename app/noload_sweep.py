"""PART H / D-210 — no-load variable-voltage test (IEEE 114-2010 §7.3.3).

IEEE Std 114-2010 §7.3.3 "No-load saturation method" (archive.org
gov.law.ieee.114.2010, OPENED 2026-11-18), verbatim:

    "Readings are then taken of voltage, current, and input power at rated
    frequency for voltages ranging from 125% of rated voltage down to a point
    where further voltage reduction increases the current."
    "The measured input power minus the resistive loss, Ph is plotted as a
    function of voltage. When the curve so obtained is extended to zero
    voltage, the intercept with the zero voltage axis is the friction and
    windage loss. The intercept may be determined more accurately by plotting
    the input power minus resistive loss against the voltage squared for
    values in the lower voltage range."
    "For most practical purposes the friction and windage loss can be measured
    with sufficient accuracy by reading simply the minimum power input as the
    voltage is reduced and then subtracting the resistive loss"

Deviations from the clause (D-210, forced by R12):
  * the sweep starts at min(measured mains, V_rated), never at 125 %;
  * it stops at the PZEM floor (80 V) or where the current rises;
  * the clause's resistive loss (Eq 16) comes from a LOCKED-ROTOR reading at
    50 % V — forbidden on this bench. Only the STATOR I²R(T) is subtracted, so
    the residual still holds the rotor I²R of the single-phase BACKWARD field.
    It is therefore labelled "no-load rotational loss (core + F&W +
    backward-field rotor I²R)", never "core loss".

Headline (owner's amendments 1–2): the STRICT LOWER BOUND is measured at the
top point, P_in − I²·R_upper, with R_upper from a hot R measured right after
the run or else the insulation-class temperature (every assumption pushes it
DOWN), minus 2·u of the meter. The P_fw / (core + backward-field) split from
the intercept is SECONDARY attribution; a NOT RESOLVED intercept leaves the
headline standing. The R-free anchor P_in(top) is always reported.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Optional, Sequence

import icontract
import numpy as np

# Refusal thresholds — literal constants, not config, since IEEE 114 does
# not tabulate them; we pick them to keep the fit from being degenerate.
from .config import PZEM_V_MIN_V  # re-exported for the wizard and tests

MIN_POINTS_FOR_FIT = 4
MIN_V_SPAN_FRACTION = 0.20


@dataclass
class SweepResult:
    """OLS regression of (P_in − I²·R_hot) vs V² over a no-load sweep.

    Attributes:
        n_points          number of (V, I, P) rows in the fit
        v_min_v, v_max_v  voltage range covered
        slope_w_per_v2    OLS slope of `y = intercept + slope·V²`
        slope_ci95        (low, high) 95 % CI on slope from covariance
        intercept_w       zero-voltage extrapolated loss (P_fw + P_core lumped)
        intercept_ci95    (low, high) 95 % CI on intercept
        r_squared         coefficient of determination
        residual_std_w    √(SSR / (n − 2))
        refused           True if the fit was refused
        refused_reason    plain-language explanation if refused
        source            IEEE 114-2010 §7.3.3 primary text (archive.org)
    """
    n_points: int
    v_min_v: float
    v_max_v: float
    slope_w_per_v2: float | None
    slope_ci95: tuple[float, float] | None
    intercept_w: float | None
    intercept_ci95: tuple[float, float] | None
    r_squared: float | None
    residual_std_w: float | None
    refused: bool
    refused_reason: str
    source: str = ("IEEE Std 114-2010 §7.3.3 — no-load saturation method "
                    "(archive.org gov.law.ieee.114.2010 djvu text, OPENED 2026-11-18, D-210).")

    def as_dict(self) -> dict:
        return asdict(self)


def _refused(n: int, v_span: float, v_max: float, reason: str) -> SweepResult:
    return SweepResult(
        n_points=n,
        v_min_v=float(v_max - v_span) if n > 0 else 0.0,
        v_max_v=float(v_max) if n > 0 else 0.0,
        slope_w_per_v2=None, slope_ci95=None,
        intercept_w=None, intercept_ci95=None,
        r_squared=None, residual_std_w=None,
        refused=True, refused_reason=reason,
    )


@icontract.require(lambda v_rms, i_rms, p_in_w:
                    len(v_rms) == len(i_rms) == len(p_in_w),
                    "v_rms, i_rms, p_in_w must have same length")
@icontract.require(lambda r_hot_ohm: (r_hot_ohm > 0) if isinstance(r_hot_ohm, (int, float))
                    else all(r > 0 for r in r_hot_ohm), "R_hot must be positive")
@icontract.require(lambda alpha: 0 < alpha < 1,
                    "significance level must be in (0, 1)")
def fit_sweep(v_rms: Sequence[float],
               i_rms: Sequence[float],
               p_in_w: Sequence[float],
               r_hot_ohm: float | Sequence[float],
               alpha: float = 0.05) -> SweepResult:
    """Fit  P_in − I²·R_hot  as a linear function of V².

    Args:
        v_rms:  RMS voltage per step (V), same length as i_rms and p_in_w
        i_rms:  RMS current per step (A)
        p_in_w: real input power per step (W)
        r_hot_ohm: stator winding resistance at operating temperature (Ω) —
                   one value, or one per point (D-210: R(T) at each point)
        alpha:  1 − CI coverage (default 0.05 → 95 % CI)

    Returns:
        SweepResult; refused=True when the sweep is degenerate.
    """
    V = np.asarray(v_rms, dtype=float)
    I = np.asarray(i_rms, dtype=float)
    P = np.asarray(p_in_w, dtype=float)
    n = int(V.size)
    if not (n == I.size == P.size):
        raise ValueError("v_rms, i_rms, p_in_w must have the same length")

    v_max = float(np.max(V)) if n > 0 else 0.0
    v_span = float(np.max(V) - np.min(V)) if n > 0 else 0.0

    if n < MIN_POINTS_FOR_FIT:
        return _refused(n, v_span, v_max,
            f"{n} points; need at least {MIN_POINTS_FOR_FIT} "
            "for a defensible OLS intercept + slope with a 95 % CI.")
    if v_max <= 0 or v_span / v_max < MIN_V_SPAN_FRACTION:
        return _refused(n, v_span, v_max,
            f"voltage range V_span / V_max = {v_span/v_max:.3f} "
            f"< {MIN_V_SPAN_FRACTION:.2f} — sweep too flat to determine "
            "the zero-voltage intercept; extend the sweep to at least "
            f"{MIN_V_SPAN_FRACTION*100:.0f} % of V_max.")

    R = np.broadcast_to(np.asarray(r_hot_ohm, dtype=float), V.shape)
    y = P - (I ** 2) * R               # P_in − I²·R_hot
    x = V ** 2

    # OLS with statsmodels for principled CI from covariance
    import statsmodels.api as sm
    X = sm.add_constant(x)             # design matrix with intercept
    model = sm.OLS(y, X).fit()
    intercept = float(model.params[0])
    slope = float(model.params[1])
    ci = model.conf_int(alpha=alpha)   # rows: [intercept CI], [slope CI]
    intercept_ci = (float(ci[0][0]), float(ci[0][1]))
    slope_ci     = (float(ci[1][0]), float(ci[1][1]))
    r2 = float(model.rsquared)
    resid_std = float(np.sqrt(model.mse_resid)) if n > 2 else float("nan")

    return SweepResult(
        n_points=n,
        v_min_v=float(np.min(V)),
        v_max_v=v_max,
        slope_w_per_v2=slope,
        slope_ci95=slope_ci,
        intercept_w=intercept,
        intercept_ci95=intercept_ci,
        r_squared=r2,
        residual_std_w=resid_std,
        refused=False,
        refused_reason="",
    )


# ─── D-210: ceiling, steps, strict lower bound, secondary split ─────────────
def v_ceiling(mains_v: Sequence[float], v_rated: Optional[float]) -> tuple[Optional[float], str]:
    """R12: never above measured mains. Ceiling = min(every mains reading, V_rated)."""
    m = [float(x) for x in mains_v if x is not None and math.isfinite(x) and x > 0]
    if not m:
        return None, "no measured mains voltage — sweep refused (R12: never above measured mains)"
    lo = min(m)
    if v_rated and v_rated < lo:
        return float(v_rated), "nameplate V_rated"
    return lo, "measured mains"


def sweep_steps(ceiling_v: float) -> tuple[float, ...]:
    """Ceiling first, then every multiple of SWEEP_STEP_V below it, down to the PZEM floor."""
    from .config import SWEEP_STEP_V
    steps = [round(float(ceiling_v), 1)]
    v = math.floor(ceiling_v / SWEEP_STEP_V) * SWEEP_STEP_V
    if v >= ceiling_v:
        v -= SWEEP_STEP_V
    while v >= PZEM_V_MIN_V:
        steps.append(float(v))
        v -= SWEEP_STEP_V
    return tuple(steps)


@dataclass
class SweepPoint:
    v: float
    i: float
    p: float
    t_housing_c: float          # max of the probes at this point (winding lower bound)


@dataclass
class SweepSeparation:
    label: str
    v_top_v: Optional[float]
    i_top_a: Optional[float]
    p_in_top_w: Optional[float]            # R-free anchor: total no-load loss at V_top
    r_best_ohm: Optional[float]            # R at the housing temperature (best estimate)
    rotational_best_w: Optional[float]
    r_upper_ohm: Optional[float]
    r_upper_source: str
    rotational_strict_w: Optional[float]   # P_in − I²·R_upper at V_top
    u_meter_w: Optional[float]
    headline_lower_bound_w: Optional[float]  # strict − 2·u_meter  ← THE HEADLINE
    fit: Optional[dict]
    p_fw_w: Optional[float]
    p_fw_ci95: Optional[tuple]
    p_fw_status: str
    p_fw_min_power_w: Optional[float]      # IEEE 114 §7.3.3 practical cross-check
    p_core_bf_w: Optional[float]           # core + backward-field rotor I²R at V_top (secondary)
    notes: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


ROTATIONAL_LABEL = ("no-load rotational loss = core + friction & windage + backward-field rotor I²R "
                    "(single-phase; only stator I²R subtracted — no locked-rotor test, R12)")


def separate(points: Sequence[SweepPoint], *, r_cold_ohm: Optional[float],
             r_cold_temp_c: Optional[float], v_rated: Optional[float],
             insulation_class: Optional[str], hot_r_ohm: Optional[float] = None) -> SweepSeparation:
    """D-210 (EQ-41/42): headline strict lower bound + secondary P_fw split."""
    from .config import (
        INSULATION_CLASS_LIMIT_C,
        INSULATION_CLASS_UNKNOWN_C,
        PZEM_ACCURACY_FRAC,
        SWEEP_FIT_V_MAX_FRAC,
    )
    from .power_analysis import r_hot
    notes: list[str] = []
    pts = [p for p in points if all(math.isfinite(x) for x in (p.v, p.i, p.p))]
    if not pts:
        return SweepSeparation(ROTATIONAL_LABEL, None, None, None, None, None, None, "", None, None,
                               None, None, None, None, "REFUSED: no points", None, None,
                               ["INSUFFICIENT DATA — no valid sweep point"])
    top = max(pts, key=lambda p: p.v)
    out: dict[str, Any] = dict(label=ROTATIONAL_LABEL, v_top_v=top.v, i_top_a=top.i, p_in_top_w=round(top.p, 2))
    if not r_cold_ohm or r_cold_ohm <= 0:
        notes.append("INSUFFICIENT DATA — no cold winding resistance: only the R-free anchor "
                     "P_in(V_top) is reported (R8).")
        return SweepSeparation(**out, r_best_ohm=None, rotational_best_w=None, r_upper_ohm=None,
                               r_upper_source="", rotational_strict_w=None, u_meter_w=None,
                               headline_lower_bound_w=None, fit=None, p_fw_w=None, p_fw_ci95=None,
                               p_fw_status="REFUSED: no cold R", p_fw_min_power_w=None,
                               p_core_bf_w=None, notes=notes)
    t_ref = 20.0 if r_cold_temp_c is None else float(r_cold_temp_c)
    if r_cold_temp_c is None:
        notes.append("Cold-R temperature not recorded — taken as 20 °C.")

    def r_at(t):
        return r_hot(r_cold_ohm, t, t_ref) if math.isfinite(t) else float("nan")

    r_best = r_at(top.t_housing_c)
    if hot_r_ohm and hot_r_ohm > 0:
        r_up, src = float(hot_r_ohm), "hot R measured right after the run (multimeter)"
        notes.append("Hot R read after switch-off: the winding cools meanwhile, so R is read "
                     "slightly low (bound direction caveat, D-210).")
    else:
        cls = (insulation_class or "").strip().upper()
        t_up = INSULATION_CLASS_LIMIT_C.get(cls, INSULATION_CLASS_UNKNOWN_C)
        r_up = r_at(t_up)
        src = (f"insulation class {cls} temperature {t_up:.0f} °C (upper bound on the winding)"
               if cls in INSULATION_CLASS_LIMIT_C else
               f"insulation class unknown → {t_up:.0f} °C, the highest class (bound can only move down)")
    rot_best = top.p - top.i ** 2 * r_best if math.isfinite(r_best) else None
    rot_strict = top.p - top.i ** 2 * r_up
    # meter: PZEM ±0.5 % on P and on I (→ 1 % on I²R), rectangular → /√3 (JCGM 100 §4.3.7)
    u_m = math.hypot(PZEM_ACCURACY_FRAC * top.p, 2 * PZEM_ACCURACY_FRAC * top.i ** 2 * r_up) / math.sqrt(3)
    headline = rot_strict - 2 * u_m
    # secondary split: intercept over the lower voltage range, per-point R(T) best estimate
    vmax = SWEEP_FIT_V_MAX_FRAC * v_rated if v_rated else float("inf")
    low = [p for p in pts if p.v <= vmax and math.isfinite(r_at(p.t_housing_c))]
    fit = fit_sweep([p.v for p in low], [p.i for p in low], [p.p for p in low],
                    [r_at(p.t_housing_c) for p in low]) if low else None
    p_fw = ci = None
    if fit is None or fit.refused:
        status = f"REFUSED: {fit.refused_reason if fit else 'no point in the lower voltage range'}"
    else:
        ci = fit.intercept_ci95
        if ci and ci[0] > 0:
            status, p_fw = "RESOLVED", fit.intercept_w
        else:
            status = "NOT RESOLVED (95 % CI includes 0) — headline unaffected"
    resid = [p.p - p.i ** 2 * r_at(p.t_housing_c) for p in pts if math.isfinite(r_at(p.t_housing_c))]
    p_min = min(resid) if resid else None
    core_bf = (rot_best - p_fw) if (rot_best is not None and p_fw is not None) else None
    if v_rated and top.v < v_rated:
        notes.append(f"V_top {top.v:.1f} V < V_rated {v_rated:.0f} V — losses at V_top are lower than at "
                     "V_rated, so the bound stays a lower bound.")
    return SweepSeparation(
        **out, r_best_ohm=round(r_best, 4) if math.isfinite(r_best) else None,
        rotational_best_w=None if rot_best is None else round(rot_best, 2),
        r_upper_ohm=round(r_up, 4), r_upper_source=src,
        rotational_strict_w=round(rot_strict, 2), u_meter_w=round(u_m, 2),
        headline_lower_bound_w=round(headline, 2), fit=None if fit is None else fit.as_dict(),
        p_fw_w=None if p_fw is None else round(p_fw, 2), p_fw_ci95=ci, p_fw_status=status,
        p_fw_min_power_w=None if p_min is None else round(p_min, 2),
        p_core_bf_w=None if core_bf is None else round(core_bf, 2), notes=notes)


if __name__ == "__main__":
    # Ponytail self-check: synthetic sweep with known P_fw = 25 W and
    # slope 0.003 W/V², plus 1 W Gaussian noise. Fit should recover.
    rng = np.random.default_rng(0)
    Vs = np.array([260.0, 240.0, 220.0, 200.0, 180.0, 160.0, 140.0, 120.0])
    Is = np.full_like(Vs, 3.0)
    R_hot = 2.0
    P_true = 25.0 + 0.003 * Vs ** 2 + (Is ** 2) * R_hot
    P_meas = P_true + rng.normal(0, 1.0, size=Vs.size)
    r = fit_sweep(list(Vs), list(Is), list(P_meas), R_hot)
    assert not r.refused
    assert abs((r.intercept_w or 0) - 25.0) < 5.0, r
    assert abs((r.slope_w_per_v2 or 0) - 0.003) < 0.001, r
    print(f"H self-check OK: intercept = {r.intercept_w:.2f} W  "
          f"(CI {r.intercept_ci95[0]:.1f}, {r.intercept_ci95[1]:.1f}); "
          f"slope = {r.slope_w_per_v2:.5f} W/V²; R² = {r.r_squared:.4f}")

    # Refusal checks
    r_short = fit_sweep([230.0, 220.0], [3.0, 3.0], [45.0, 42.0], 2.0)
    assert r_short.refused and "need at least" in r_short.refused_reason
    print(f"H refusal on 2 points: {r_short.refused_reason}")

    r_flat = fit_sweep([230, 232, 234, 236, 238],
                        [3, 3, 3, 3, 3],
                        [45, 46, 47, 48, 49], 2.0)
    assert r_flat.refused and "flat" in r_flat.refused_reason
    print(f"H refusal on flat sweep: {r_flat.refused_reason}")
