"""D-81 (PART G) — Sub-Study D expansion: cooling restriction + mounting.

Two-phase protocol per motor:

  PHASE 1 (G1/G2) — cooling-restriction sequence, three obstruction levels:
      unobstructed → 50 % blocked → 100 % blocked (fan cowl inlet cover).
      Short runs only. Fixed-input, fixed-voltage. Abort on IEC 60034-1
      Class F rise limit (105 K above 40 °C ambient) or on MAX_RUN_S,
      whichever comes first. Never on a guessed °C/min rate.

  PHASE 2 (G3) — mounting comparison, same motor, same session:
      bolted (torqued) vs unbolted (finger-tight). 0.5-5 Hz band RMS from
      PART C `vibration_metrics.compute_metrics` is the primary signal
      (comfortably inside 100 Hz stream Nyquist 50 Hz).

Three-point thermal validation (G2): with input electrical power held
constant across obstruction levels, blocking reduces hA → τ rises and
ΔT∞ rises, but their RATIO P = m·c·ΔT∞/τ (EQ-20) must hold since P is
unchanged. Comparing P_thermal across the three runs is a test of the
lumped-capacitance model form; agreement means the model form is correct
independent of the absolute value of m or c. Divergence is reported
honestly, never averaged away.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from statistics import mean, stdev

import numpy as np

from .thermal_attribution import compute_attribution
from .thermal_dynamics import (
    LIMITATION_NOTE,
    fit_probe,
    thermal_input_power,
)

# ─────────────────────────────────────────────────────────────────────────────
# G1 — safety gate. IEC 60034-1:2017 Table 7 (resistance-method) rise limits:
#   Class B → 80 K, Class F → 105 K, Class H → 125 K above 40 °C ambient.
# We measure HOUSING temperature (not winding); the resistance-method limit
# applied to housing is conservative (housing runs cooler than winding by
# ~5-10 K per D-85 thermal_correction). Abort at limit_c even so — errs safe.
# ─────────────────────────────────────────────────────────────────────────────
IEC_60034_1_RISE_LIMITS_K = {
    "B": 80.0, "F": 105.0, "H": 125.0,
}
IEC_60034_1_REFERENCE_AMBIENT_C = 40.0
MAX_RUN_S_HARD_CAP = 900.0                # ponytail: 15 min ceiling, extend if needed


@dataclass
class CoolingRun:
    """One cooling-restriction level. Timestamps + probe traces + fit result."""
    obstruction_level: str                # "unobstructed" | "50pct" | "100pct"
    duration_s: float
    t_ambient_c: float
    # Fit outputs (from thermal_dynamics.fit_probe on the shaft or fan probe)
    dT_infty_c: float | None
    tau_s: float | None
    dT_infty_ci95: tuple[float, float] | None
    tau_ci95: tuple[float, float] | None
    r_squared: float
    refused_reason: str | None
    # Derived
    p_in_thermal_w: float | None          # m·c·ΔT∞/τ (EQ-20)
    cei: float | None                     # EQ-22, if end-of-test temps supplied
    # Safety
    aborted_at_iec_limit: bool
    iec_class_assumed: str
    iec_limit_k: float

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class SubStudyDResult:
    motor_id: str
    m_motor_kg: float | None              # None = unknown (D-151) → P_thermal refused
    c_eff_j_per_kg_k: float
    p_in_electrical_w: float | None       # median measured PZEM P over the runs; None = not measured
    cooling_runs: list                    # list[CoolingRun]
    # G2 three-point validation
    p_thermal_cv_pct: float | None        # coefficient of variation across the 3 runs
    p_thermal_agreement_verdict: str
    # G3 mounting comparison
    vib_band_low_bolted_g: float | None
    vib_band_low_unbolted_g: float | None
    mounting_ratio: float | None          # unbolted / bolted
    mounting_verdict: str
    # Provenance
    limitation: str = LIMITATION_NOTE
    dated: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def _hit_iec_limit(T_current_c: float, T_ambient_c: float,
                    iec_class: str) -> bool:
    """Abort gate: True when rise-above-ambient exceeds the class limit."""
    limit = IEC_60034_1_RISE_LIMITS_K[iec_class]
    return (T_current_c - T_ambient_c) >= limit


def analyse_cooling_run(obstruction_level: str,
                         t_s: np.ndarray,
                         T_probe_c: np.ndarray,
                         t_ambient_c: float,
                         m_motor_kg: float | None,
                         p_in_electrical_w: float | None,
                         iec_class: str = "F",
                         c_eff_j_per_kg_k: float = 500.0,
                         T_fan_end: float | None = None,
                         T_shaft_end: float | None = None,
                         T_cable_end: float | None = None,
                         ) -> CoolingRun:
    """Fit T(t) at this obstruction level, compute P_in_thermal, log
    whether the run hit the IEC rise-limit safety gate."""
    fit = fit_probe(f"probe_{obstruction_level}", t_s, T_probe_c)
    T_final = float(T_probe_c[-1]) if len(T_probe_c) else float("nan")
    hit_limit = _hit_iec_limit(T_final, t_ambient_c, iec_class)
    p_thermal = None
    # D-151: no motor mass → no P_thermal (EQ-20 needs m); never a guessed mass.
    if m_motor_kg is not None and fit.dT_infty_c is not None and fit.tau_s and fit.tau_s > 0:
        rpt = thermal_input_power(
            m_motor_kg=m_motor_kg, fit=fit,
            c_eff_j_per_kg_k=c_eff_j_per_kg_k,
            p_in_electrical_w=p_in_electrical_w,
        )
        p_thermal = rpt.p_in_thermal_w
    cei = None
    if all(x is not None for x in (T_fan_end, T_shaft_end, T_cable_end)):
        attr = compute_attribution(
            dT_fan=T_fan_end - t_ambient_c,      # type: ignore[operator]
            dT_shaft=T_shaft_end - t_ambient_c,  # type: ignore[operator]
            dT_cable=T_cable_end - t_ambient_c,  # type: ignore[operator]
            T_fan_end=T_fan_end, T_shaft_end=T_shaft_end,
            T_cable_end=T_cable_end, T_ambient=t_ambient_c,
        )
        cei = attr.cei
    return CoolingRun(
        obstruction_level=obstruction_level,
        duration_s=float(t_s[-1] - t_s[0]) if len(t_s) > 1 else 0.0,
        t_ambient_c=t_ambient_c,
        dT_infty_c=fit.dT_infty_c,
        tau_s=fit.tau_s,
        dT_infty_ci95=fit.dT_infty_ci95,
        tau_ci95=fit.tau_ci95,
        r_squared=fit.r_squared,
        refused_reason=fit.refused_reason,
        p_in_thermal_w=p_thermal,
        cei=cei,
        aborted_at_iec_limit=hit_limit,
        iec_class_assumed=iec_class,
        iec_limit_k=IEC_60034_1_RISE_LIMITS_K[iec_class],
    )


def three_point_verdict(runs: list) -> tuple[float | None, str]:
    """G2 mandate: P_thermal must agree across the three obstruction levels
    since electrical P_in is held constant. Compute CV = stdev/mean and
    verdict."""
    ps = [r.p_in_thermal_w for r in runs if r.p_in_thermal_w is not None]
    if len(ps) < 2:
        return None, ("INSUFFICIENT_DATA — need at least two runs with a "
                       "successful exponential fit for the three-point "
                       "agreement check. See individual runs' refused_reason.")
    mu = mean(ps)
    if mu == 0:
        return None, "INSUFFICIENT_DATA — mean P_thermal is zero"
    sd = stdev(ps) if len(ps) > 1 else 0.0
    cv = 100.0 * sd / abs(mu)
    if cv < 15.0:
        v = (f"AGREES — P_thermal across {len(ps)} cooling levels varies by "
             f"{cv:.1f}% (CV < 15%). Lumped model form validated.")
    elif cv < 30.0:
        v = (f"MARGINAL — P_thermal CV = {cv:.1f}% across {len(ps)} levels. "
             f"Model form partially valid; report each level separately.")
    else:
        v = (f"DIVERGES — P_thermal CV = {cv:.1f}% across {len(ps)} levels. "
             f"Lumped-capacitance model form is failing for this motor; "
             f"per-level values are the truth, do NOT average them.")
    return round(cv, 2), v


def analyse_mounting_comparison(
    bolted_band_rms_low_g: float | None,
    unbolted_band_rms_low_g: float | None,
) -> tuple[float | None, str]:
    """G3 comparison — 0.5-5 Hz band RMS from vibration_metrics.compute_metrics
    is the primary signal (rigid-body mounting excitation, well inside 100 Hz
    stream Nyquist). Report the ratio, not absolute values (per R4)."""
    if bolted_band_rms_low_g is None or unbolted_band_rms_low_g is None:
        return None, ("INSUFFICIENT_DATA — need both bolted and unbolted "
                       "0.5-5 Hz band RMS. Run vibration_metrics on both "
                       "captures.")
    if bolted_band_rms_low_g <= 0:
        return None, ("BOLTED_BASELINE_ZERO — bolted 0.5-5 Hz RMS is zero; "
                       "check probe seating.")
    r = unbolted_band_rms_low_g / bolted_band_rms_low_g
    if r <= 1.3:
        v = (f"STABLE — unbolted/bolted 0.5-5 Hz RMS ratio = {r:.2f} "
             f"(<= 1.3). Motor tolerates finger-tight mounting.")
    elif r <= 2.5:
        v = (f"SENSITIVE — ratio = {r:.2f}. Motor benefits from rigid mount.")
    else:
        v = (f"UNSTABLE — ratio = {r:.2f}. Motor requires rigid mount; "
             f"finger-tight install produces excessive rigid-body excitation.")
    return round(r, 3), v


def build_sub_study_d(
    motor_id: str,
    m_motor_kg: float | None,
    p_in_electrical_w: float | None,
    cooling_runs: list,
    bolted_band_rms_low_g: float | None = None,
    unbolted_band_rms_low_g: float | None = None,
    c_eff_j_per_kg_k: float = 500.0,
) -> SubStudyDResult:
    """Assemble the full Sub-Study D report from pre-analysed cooling runs
    (from analyse_cooling_run) and vibration band RMS values (from
    vibration_metrics.compute_metrics)."""
    from datetime import datetime

    from .config import KKTC_TZ
    cv, verdict_p = three_point_verdict(cooling_runs)
    ratio, verdict_m = analyse_mounting_comparison(
        bolted_band_rms_low_g, unbolted_band_rms_low_g,
    )
    return SubStudyDResult(
        motor_id=motor_id,
        m_motor_kg=m_motor_kg,
        c_eff_j_per_kg_k=c_eff_j_per_kg_k,
        p_in_electrical_w=p_in_electrical_w,
        cooling_runs=[r.as_dict() for r in cooling_runs],
        p_thermal_cv_pct=cv,
        p_thermal_agreement_verdict=verdict_p,
        vib_band_low_bolted_g=bolted_band_rms_low_g,
        vib_band_low_unbolted_g=unbolted_band_rms_low_g,
        mounting_ratio=ratio,
        mounting_verdict=verdict_m,
        dated=datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
    )


if __name__ == "__main__":
    # Ponytail self-check — simulate three cooling runs at the same P_electrical
    # but with rising τ (obstruction narrows hA → τ = m·c/hA grows and
    # ΔT∞ = P/hA grows in lock-step so P = m·c·ΔT∞/τ stays the same).
    from .thermal_dynamics import _exp_model
    rng = np.random.default_rng(0)
    m = 15.0; c = 500.0; P_elec = 200.0
    hA_series = [4.0, 2.0, 1.0]     # hA halves each level
    runs = []
    for lvl, hA in zip(("unobstructed", "50pct", "100pct"), hA_series):
        tau = m * c / hA
        dT_inf = P_elec / hA
        t = np.linspace(0, 3 * tau, 60)
        T = _exp_model(t, 25.0, dT_inf, tau) + rng.normal(0, 0.5, size=t.size)
        runs.append(analyse_cooling_run(
            obstruction_level=lvl, t_s=t, T_probe_c=T,
            t_ambient_c=25.0, m_motor_kg=m, p_in_electrical_w=P_elec,
        ))
    r = build_sub_study_d("test_motor", m, P_elec, runs,
                            bolted_band_rms_low_g=0.02,
                            unbolted_band_rms_low_g=0.05)
    print(f"P_thermal per level: "
          f"{[cr['p_in_thermal_w'] for cr in r.cooling_runs]}")
    print(f"CV: {r.p_thermal_cv_pct}%  →  {r.p_thermal_agreement_verdict}")
    print(f"mounting ratio: {r.mounting_ratio}  →  {r.mounting_verdict}")
    # All three should give P ≈ 200 W; CV should be small
    assert all(180 < cr["p_in_thermal_w"] < 220 for cr in r.cooling_runs), r
    assert r.p_thermal_cv_pct is not None and r.p_thermal_cv_pct < 15.0
    assert r.mounting_ratio == 2.5 and "SENSITIVE" in r.mounting_verdict
