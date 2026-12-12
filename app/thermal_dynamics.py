"""D-84 (PART D4 + D5) — first-order thermal dynamics: exponential fit
and inferred thermal input power.

Replaces the linear-extrapolation heating verdicts of heating_reference.py
with a physical fit:

    T(t) = T_amb + ΔT∞ · (1 − exp(−t/τ))          — EQ-19

Fit is per probe with scipy.optimize.curve_fit. Parameter CIs (95%) come
from the covariance matrix (EQ-31). If the observation window is shorter
than one time constant τ (i.e. we haven't seen the exponential curve enough
to identify its asymptote), ΔT∞ is refused with an explanatory string —
this kills both the 219 °C extrapolation and the 60 s → 5 min scaling.

Thermal input power inversion — EQ-20 in the register:

    P_in_thermal = m · c · ΔT∞ / τ

Register the equation with full derivation and all three verification checks
in `app/equation_register.py` (EQ-19, EQ-20, EQ-31). Default
`c_eff = 500 J/(kg·K)` for a mixed-material fractional-kW SP motor
(steel + copper + aluminium, DERIVED — see Bergman et al. 8th ed §5.3 and
Fitzgerald ch 5 for per-material specific-heat values).

LIMITATION (mandatory, propagated into every output using this module):
Housing thermocouples measure shell temperature, not winding temperature.
The lumped-capacitance model treats the motor as a single thermal mass,
which it is not (rotor, stator, housing are distinct). The absolute value
of P_in_thermal WILL under-estimate. This is an order-of-magnitude cross-
check against electrical P_in, not a calibrated absolute measurement. The
STRONG form is the ratio ΔT∞/τ compared across cooling conditions (PART G)
which does NOT depend on m or c — that ratio's agreement across the
three-point cooling sweep is the real validation.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

import icontract
import numpy as np
from scipy.optimize import curve_fit

C_EFF_MIXED_MOTOR_J_PER_KG_K = 500.0     # DERIVED — mixed steel/copper/aluminium
                                          # (typical for fractional-kW SP motor)


LIMITATION_NOTE = (
    "Housing thermocouples measure shell temperature, not winding "
    "temperature; the lumped-capacitance model treats the motor as a single "
    "thermal mass which it is not (rotor, stator, housing are distinct). "
    "Absolute P_in_thermal will under-estimate. This is an order-of-magnitude "
    "cross-check against electrical P_in, not a calibrated measurement. The "
    "STRONG form is the ratio ΔT∞/τ compared across cooling conditions "
    "(PART G) which does not depend on m or c."
)


@dataclass
class ExpFit:
    """One probe's fit."""
    probe: str                       # "T_fan" | "T_shaft" | "T_cable"
    T_ambient_c: float               # from fit
    dT_infty_c: float | None         # None if window too short
    tau_s: float | None
    dT_infty_ci95: tuple[float, float] | None
    tau_ci95: tuple[float, float] | None
    r_squared: float
    n_points: int
    window_s: float
    window_over_tau: float | None    # window_s / tau_s
    refused_reason: str | None       # non-null if we refuse ΔT∞
    residual_std_c: float

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class ThermalPowerReport:
    """Cross-check between electrical and thermal input power."""
    m_motor_kg: float
    c_eff_j_per_kg_k: float
    dT_infty_c: float | None          # peak-of-three (or a chosen probe)
    tau_s: float | None
    p_in_thermal_w: float | None
    p_in_thermal_ci95_w: tuple[float, float] | None
    p_in_electrical_w: float | None
    agreement_ratio: float | None     # p_in_thermal / p_in_electrical
    flag_large_discrepancy: bool      # true if ratio outside [0.5, 2.0]
    limitation: str = LIMITATION_NOTE

    def as_dict(self) -> dict:
        return asdict(self)


def _exp_model(t, T_amb, dT_inf, tau):
    return T_amb + dT_inf * (1.0 - np.exp(-t / tau))


@icontract.require(lambda t_s, T_c: len(t_s) == len(T_c),
                    "t_s and T_c must have the same length")
@icontract.require(lambda probe: probe and isinstance(probe, str))
def fit_probe(probe: str, t_s: np.ndarray, T_c: np.ndarray) -> ExpFit:
    """Fit T(t) = T_amb + ΔT∞·(1 − exp(−t/τ)) with scipy.curve_fit.

    Refuses ΔT∞ + τ if the observation window is shorter than one τ.
    """
    t = np.asarray(t_s, dtype=float)
    T = np.asarray(T_c, dtype=float)
    if t.size < 5:
        return ExpFit(probe, T_ambient_c=float(T[0]) if T.size else float("nan"),
                      dT_infty_c=None, tau_s=None,
                      dT_infty_ci95=None, tau_ci95=None,
                      r_squared=float("nan"), n_points=int(t.size),
                      window_s=0.0, window_over_tau=None,
                      refused_reason="fewer than 5 points; not enough to fit "
                                     "three parameters",
                      residual_std_c=float("nan"))
    T0 = float(T[0])
    dT_final = float(T[-1] - T0)
    window = float(t[-1] - t[0])
    # Initial guesses: T_amb = T0, dT∞ ≈ dT_final (LOWER bound), tau ≈ window/2
    p0 = [T0, max(dT_final, 1.0), max(window / 2.0, 1.0)]
    try:
        popt, pcov = curve_fit(_exp_model, t, T, p0=p0,
                                bounds=([-50.0, -50.0, 1.0],
                                        [200.0, 500.0, 1.0e6]),
                                maxfev=10_000)
    except Exception as e:
        return ExpFit(probe, T_ambient_c=T0, dT_infty_c=None, tau_s=None,
                      dT_infty_ci95=None, tau_ci95=None,
                      r_squared=float("nan"), n_points=int(t.size),
                      window_s=window, window_over_tau=None,
                      refused_reason=f"curve_fit failed: {e}",
                      residual_std_c=float("nan"))
    T_amb, dT_inf, tau = float(popt[0]), float(popt[1]), float(popt[2])
    perr = np.sqrt(np.diag(pcov))
    fitted = _exp_model(t, *popt)
    ss_res = float(np.sum((T - fitted) ** 2))
    ss_tot = float(np.sum((T - T.mean()) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else float("nan")
    resid_std = float(np.std(T - fitted, ddof=3)) if t.size > 3 else float("nan")
    wot = window / tau if tau > 0 else None
    # Refuse if observation window shorter than 1·τ (D4)
    if wot is not None and wot < 1.0:
        return ExpFit(probe, T_ambient_c=T_amb, dT_infty_c=None, tau_s=tau,
                      dT_infty_ci95=None,
                      tau_ci95=(tau - 1.96 * perr[2], tau + 1.96 * perr[2]),
                      r_squared=r2, n_points=int(t.size),
                      window_s=window, window_over_tau=wot,
                      refused_reason=(
                          f"observation window {window:.1f} s shorter than "
                          f"one thermal time constant τ={tau:.1f} s "
                          f"(window/τ = {wot:.2f} < 1.0); equilibrium rise "
                          f"not determinable"),
                      residual_std_c=resid_std)
    return ExpFit(
        probe=probe,
        T_ambient_c=T_amb,
        dT_infty_c=dT_inf,
        tau_s=tau,
        dT_infty_ci95=(dT_inf - 1.96 * perr[1], dT_inf + 1.96 * perr[1]),
        tau_ci95=(tau - 1.96 * perr[2], tau + 1.96 * perr[2]),
        r_squared=r2,
        n_points=int(t.size),
        window_s=window,
        window_over_tau=wot,
        refused_reason=None,
        residual_std_c=resid_std,
    )


def thermal_input_power(m_motor_kg: float,
                         fit: ExpFit,
                         c_eff_j_per_kg_k: float = C_EFF_MIXED_MOTOR_J_PER_KG_K,
                         p_in_electrical_w: float | None = None,
                         ) -> ThermalPowerReport:
    """Compute P_in_thermal = m · c · ΔT∞ / τ  (EQ-20) with uncertainty from
    the fit. Refuses if the fit refused ΔT∞."""
    if fit.dT_infty_c is None or fit.tau_s is None or fit.tau_s <= 0:
        return ThermalPowerReport(
            m_motor_kg=m_motor_kg, c_eff_j_per_kg_k=c_eff_j_per_kg_k,
            dT_infty_c=None, tau_s=fit.tau_s,
            p_in_thermal_w=None, p_in_thermal_ci95_w=None,
            p_in_electrical_w=p_in_electrical_w,
            agreement_ratio=None,
            flag_large_discrepancy=False,
        )
    P = m_motor_kg * c_eff_j_per_kg_k * fit.dT_infty_c / fit.tau_s
    # Propagate: relative variance approx sum of relative variances of ΔT∞ and τ.
    # u_rel(ΔT∞) ≈ (CI/2)/ΔT∞;  u_rel(τ) ≈ (CI/2)/τ.  P has the same rel error.
    if fit.dT_infty_ci95 is not None and fit.tau_ci95 is not None:
        u_dT = 0.5 * (fit.dT_infty_ci95[1] - fit.dT_infty_ci95[0]) / 1.96
        u_tau = 0.5 * (fit.tau_ci95[1] - fit.tau_ci95[0]) / 1.96
        rel = ((u_dT / max(abs(fit.dT_infty_c), 1e-6)) ** 2 +
               (u_tau / max(abs(fit.tau_s), 1e-6)) ** 2) ** 0.5
        u_P = abs(P) * rel
        ci = (P - 1.96 * u_P, P + 1.96 * u_P)
    else:
        ci = None
    ratio = None; flag = False
    if p_in_electrical_w is not None and p_in_electrical_w > 0:
        ratio = P / p_in_electrical_w
        flag = ratio > 2.0 or ratio < 0.5
    return ThermalPowerReport(
        m_motor_kg=m_motor_kg, c_eff_j_per_kg_k=c_eff_j_per_kg_k,
        dT_infty_c=round(fit.dT_infty_c, 2),
        tau_s=round(fit.tau_s, 1),
        p_in_thermal_w=round(P, 1),
        p_in_thermal_ci95_w=(round(ci[0], 1), round(ci[1], 1)) if ci else None,
        p_in_electrical_w=round(p_in_electrical_w, 1) if p_in_electrical_w else None,
        agreement_ratio=round(ratio, 3) if ratio is not None else None,
        flag_large_discrepancy=flag,
    )




def thermal_resistance(fit: ExpFit, p_loss_w: float | None) -> dict:
    """D-213 (EQ-46): R_th = ΔT∞ / P_loss (K/W), housing-probe to ambient.
    Uncoupled run → all input power is loss. Refused when the fit refused ΔT∞
    (window shorter than one τ) or the loss is unknown (R8)."""
    if fit.dT_infty_c is None:
        return {"probe": fit.probe, "r_th_k_per_w": None, "dT_infty_c": None, "tau_s": fit.tau_s,
                "refused_reason": fit.refused_reason or "no ΔT∞"}
    if fit.dT_infty_c <= 0:
        return {"probe": fit.probe, "r_th_k_per_w": None, "dT_infty_c": round(fit.dT_infty_c, 2),
                "tau_s": fit.tau_s, "refused_reason": "probe did not heat (ΔT∞ ≤ 0) — R_th undefined"}
    if not p_loss_w or p_loss_w <= 0:
        return {"probe": fit.probe, "r_th_k_per_w": None, "dT_infty_c": round(fit.dT_infty_c, 2),
                "tau_s": fit.tau_s, "refused_reason": "INSUFFICIENT DATA — no loss figure"}
    return {"probe": fit.probe, "r_th_k_per_w": round(fit.dT_infty_c / p_loss_w, 4),
            "dT_infty_c": round(fit.dT_infty_c, 2), "tau_s": round(fit.tau_s or 0.0, 1),
            "refused_reason": None}


if __name__ == "__main__":
    # Ponytail self-check: synthesise a first-order response and confirm fit.
    tau_true = 300.0; dT_true = 60.0; T_amb_true = 25.0
    t = np.linspace(0, 3 * tau_true, 60)
    rng = np.random.default_rng(seed=0)
    T = _exp_model(t, T_amb_true, dT_true, tau_true) + rng.normal(0, 0.5, size=t.size)
    fit = fit_probe("T_cable", t, T)
    assert fit.refused_reason is None, fit.refused_reason
    assert abs(fit.dT_infty_c - dT_true) < 2.0, fit
    assert abs(fit.tau_s - tau_true) < 20.0, fit
    print(f"fit: ΔT∞={fit.dT_infty_c:.2f} (true 60)  τ={fit.tau_s:.1f} (true 300)  R²={fit.r_squared:.3f}")
    # Short window rejection
    t_short = np.linspace(0, 100.0, 20)          # 100 s << τ=300 s
    T_short = _exp_model(t_short, T_amb_true, dT_true, tau_true) + rng.normal(0, 0.5, size=t_short.size)
    fit_s = fit_probe("T_cable", t_short, T_short)
    assert fit_s.refused_reason is not None, "short window should be refused"
    print(f"short-window refused: {fit_s.refused_reason}")
    # Thermal power estimate
    rpt = thermal_input_power(m_motor_kg=15.0, fit=fit, p_in_electrical_w=800.0)
    print(f"P_in_thermal = {rpt.p_in_thermal_w} W  ratio={rpt.agreement_ratio}")
