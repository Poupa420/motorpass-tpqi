"""Power-loss / waste analysis for a single motor test.

We report waste under BOTH conditions the rig can measure:

  A) NO-LOAD run
     • The motor's shaft is uncoupled → mechanical output = 0.
     • ALL input real power is loss (iron + friction + windage + copper at
       no-load current). So "waste at no-load" = P_input_no_load exactly.
     • Waste per year at no-load = P_input × assumed_hours_per_year.

  B) LOADED (operational) run
     • Waste = losses = copper_loss (I²R_hot at operating I) + constant_loss
       (from no-load input, IEEE 112 Method-B loss segregation).
     • Estimated shaft output = P_input − losses. Efficiency = out/in.
     • This is a conservative estimate — with no dynamometer (D-01) we
       cannot measure P_out directly, so we UNDER-estimate output (and
       thus over-estimate waste) whenever there is stray load loss we
       don't account for. That direction of error is defensible: we
       won't overstate a motor's efficiency.

Money / currency conversion is intentionally excluded — tariff varies by
country + time and would erode defendability.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from math import isfinite
from typing import Optional

import icontract

from .config import (
    ASSUMED_HOURS_PER_YEAR,
    ASSUMED_LOAD_FACTOR,
    COPPER_REF_TEMP_C,
    EFF_BAND_ACCEPTABLE_MIN,
    EFF_BAND_GOOD_MIN,
    TYPICAL_HOT_WINDING_C,
)
from .tpqi import COPPER_T_K, r_correct_to_ref_temp  # 234.5 — IEEE 114 Eq (3), single owner


# D-113 Item 1: r_hot must survive real hardware. Thermocouples emit NaN
# when disconnected (D-41), DHT22 emits NaN when dead (2026-09-16). If a
# T input is NaN, the correction has no meaning — return NaN cleanly per
# R3 (null propagates, don't fabricate). R_cold comes from the operator's
# megohmmeter reading; NaN there IS a real bug upstream and must raise.
@icontract.require(lambda r_cold_ohm: isfinite(r_cold_ohm) and r_cold_ohm > 0,
                    "R_cold must be finite and positive (from operator reading)")
def r_hot(r_cold_ohm: float, t_hot_c: float,
           t_ref_c: float = COPPER_REF_TEMP_C) -> float:
    """Corrects a cold winding resistance to its hot operating value using
    the IEEE 112 exact formula for copper:

        R_hot = R_cold · (T_hot + 234.5) / (T_cold + 234.5)

    (Was previously the linear α approximation; exact form is more accurate
    for large ΔT and matches how IEEE 114-2010 §5.1.5.1.1 Eq (3) does it.)"""
    if r_cold_ohm <= 0:
        return 0.0
    # D-113 Item 1: hardware-safe NaN handling. NaN T from a disconnected
    # thermocouple or DHT propagates as NaN R_hot, per R3. Callers already
    # filter NaN downstream (validator._in_or_nan, median with NaN filter).
    if not (isfinite(t_hot_c) and isfinite(t_ref_c)):
        return float("nan")
    # Physics: T > -234.5 (copper's Curie pole for the linear α model)
    if t_hot_c <= -COPPER_T_K or t_ref_c <= -COPPER_T_K:
        raise ValueError(
            f"T must be above copper's absolute-zero pole "
            f"(-234.5 °C); got t_hot={t_hot_c}, t_ref={t_ref_c}")
    # D-185 (R6): one owner for R(T) — the same IEEE 114 Eq (3) as the TPQI
    # reference correction, evaluated from t_ref to t_hot.
    return r_correct_to_ref_temp(r_cold_ohm, t_ref_c, t_hot_c)


def _t_ref(r_cold_temp_c: Optional[float]) -> float:
    """D-200: the temperature the cold R was READ at (probe median when it was
    entered, D-154). Unknown → the 20 °C reference, as before."""
    return COPPER_REF_TEMP_C if r_cold_temp_c is None or not isfinite(r_cold_temp_c) else float(r_cold_temp_c)


@dataclass
class NoLoadWasteReport:
    """No-load-based PROJECTION of loaded-condition waste.

    The trivial "waste at no-load = every watt" statement is included for
    reference, but the useful number is the LOADED-waste estimate derived
    from:
      • measured constant loss  (no-load input P; iron + friction + windage)
      • estimated copper loss at load  (I_estimated² × R_hot)
      • conservative assumptions       (load factor 0.75, hot winding 75 °C)
    """
    # ── Measured (no-load) ──
    v_v: float
    i_a: float
    pf: float
    measured_no_load_input_w: float  # constant loss + tiny no-load copper
    apparent_va: float
    reactive_var: float
    # ── Constants used for the projection ──
    r_cold_ohm: float
    r_hot_ohm: float                 # cold R corrected to TYPICAL_HOT_WINDING_C
    hot_winding_c: float
    load_factor: float               # e.g. 0.75
    i_rated_a: float                 # from nameplate
    p_rated_kw: float                # from nameplate
    # ── Derived (loss segregation) ──
    constant_loss_w: float           # ≈ no-load input (iron + friction + windage)
    projected_load_current_a: float  # load_factor × I_rated
    projected_shaft_output_w: float  # load_factor × P_rated
    projected_copper_loss_w: float   # I_projected² × R_hot
    projected_waste_w: float         # constant + projected_copper
    projected_input_w: float         # shaft_output + waste
    projected_efficiency: float      # shaft_output / input
    efficiency_band: str
    # ── Yearly projection ──
    assumed_hours_per_year: int
    projected_wasted_kwh_per_year: float
    # ── Provenance / defence ──
    method_note: str
    verdicts: list[str]

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class LoadedWasteReport:
    """Under load, waste = copper loss + constant loss. Estimated shaft output
    = input − waste (conservative — see module docstring)."""
    v_v: float
    i_a: float
    pf: float
    input_power_w: float
    apparent_va: float
    reactive_var: float
    r_cold_ohm: float
    r_hot_ohm: float
    t_hot_c: float
    copper_loss_w: float
    constant_loss_w: Optional[float] # from separate no-load run; None = not measured (D-168)
    total_loss_w: Optional[float]    # = copper + constant; None when constant unknown
    waste_w: Optional[float]                # D-142: None when the balance is impossible
    estimated_output_w: Optional[float]
    efficiency: Optional[float]             # 0..1; None = not computable (reason in verdicts)
    efficiency_band: str             # HEALTHY / DEGRADED / POOR / INCONSISTENT / INSUFFICIENT_DATA
    assumed_hours_per_year: int
    wasted_kwh_per_year: Optional[float]
    method_note: str                 # EQ-09 + EQ-12 (IEEE 114 §7, D-27)
    verdicts: list[str]

    def as_dict(self) -> dict:
        return asdict(self)


def _band(eff: float) -> str:
    if eff >= EFF_BAND_GOOD_MIN:       return "HEALTHY"
    if eff >= EFF_BAND_ACCEPTABLE_MIN: return "DEGRADED"
    return "POOR"


def analyse_no_load(v_v: float, i_a: float, pf: float,
                     r_cold_ohm: float,
                     i_rated_a: float,
                     p_rated_kw: float,
                     load_factor: float = ASSUMED_LOAD_FACTOR,
                     hot_winding_c: float = TYPICAL_HOT_WINDING_C,
                     hours_per_year: int = ASSUMED_HOURS_PER_YEAR,
                     p_in_w: Optional[float] = None,
                     r_cold_temp_c: Optional[float] = None,   # D-200
                     ) -> NoLoadWasteReport:
    """Project loaded-condition waste from no-load measurements + nameplate
    + conservative research-based assumptions.

    Method:
      1. Measure P_no_load = V × I × PF directly (constant losses:
         iron + friction + windage — well-established IEEE 112 Method-B).
      2. Assume the motor runs at `load_factor × I_rated` in service
         (default 0.75, from US DOE MotorMaster+ pump-motor survey +
         EASA rewind guide).
      3. Correct cold winding R to a hot value using the copper temp
         coefficient at `hot_winding_c` (default 75 °C — conservative
         mid-point for Class F pump motors under 75 % load).
      4. Projected copper loss = I_projected² × R_hot.
      5. Projected waste = constant + projected copper.
      6. Projected input = shaft_output + waste;  efficiency = out / in.

    Every derivation is documented in `method_note` and the constants used
    are stored in the returned report so the JSON is self-contained.

    p_in_w (D-41 audit-fix #12): PZEM measures P directly on its DSP by
    integrating V(t)·I(t) over a mains cycle. If the caller has that value
    from the raw stream (column 3 of raw_noload.csv), it's more accurate
    than V·I·PF recomputed from the medians. Callers should pass it in.
    Fallback: if p_in_w is None or ≤ 0, fall back to V·I·PF (old behaviour)."""
    # ---- measured no-load numbers ----
    # D-41 audit-fix #12: prefer direct PZEM P; fall back to V·I·PF only if
    # the caller didn't provide it (e.g. legacy callers or when only V/I/PF
    # medians are available). PZEM v3 measures P directly and its accuracy
    # spec is ±0.5 % (V3.0 manual §1.3.5, D-166); V·I·PF from separately-sampled channels can drift 1-2 %
    # away depending on synchronisation.
    if p_in_w is not None and p_in_w > 0:
        p_no_load = float(p_in_w)
    else:
        p_no_load = max(v_v * i_a * pf, 0.0)
    # D-168 (R8): the projection needs the rated power and current. Unknown
    # (None, or a legacy 0.0) used to give shaft output 0 → η = 0 → "POOR".
    missing = [n for n, x in (("p_rated_kw", p_rated_kw), ("i_rated_a", i_rated_a)) if not x]
    if missing:
        raise ValueError(f"INSUFFICIENT_DATA — nameplate {', '.join(missing)} unknown; "
                         "loaded waste cannot be projected")
    va        = v_v * i_a
    var       = (max(va * va - p_no_load * p_no_load, 0.0)) ** 0.5

    # ---- projection ----
    r_h                 = r_hot(r_cold_ohm, hot_winding_c, _t_ref(r_cold_temp_c))
    i_projected         = load_factor * i_rated_a
    shaft_output_w      = load_factor * p_rated_kw * 1000.0
    projected_copper_w  = i_projected * i_projected * r_h
    constant_loss_w     = p_no_load          # ≈ iron + friction + windage
    projected_waste_w   = constant_loss_w + projected_copper_w
    projected_input_w   = shaft_output_w + projected_waste_w
    projected_eff       = (shaft_output_w / projected_input_w) if projected_input_w > 0 else 0.0
    band                = _band(projected_eff)
    kwh_per_year        = projected_waste_w * hours_per_year / 1000.0

    method = (
        "Loaded waste projected from no-load measurement + nameplate + "
        "cited-source assumptions. Constant loss (iron + friction + windage) "
        "taken directly from measured no-load input P (per EASA/AEMT 2003 "
        "Rewind Study, which follows IEEE 112 Method B and derives 'friction, "
        "windage and core losses' from the no-load test with stator I²R "
        "subtracted). Projected copper loss at load = (load_factor × I_rated)² "
        "× R_hot, where R_hot is the cold winding R corrected via the copper "
        "temperature coefficient at TYPICAL_HOT_WINDING_C. Load factor 0.75 "
        "is DOE/BPA CH-17 (1992) verbatim: 'Optimum efficiency is at 75 % of "
        "rated load'. R_hot temperature 75 °C is conservative below the IEC "
        "60034-1 Table 7 Class F design rise (105 K above 40 °C ambient → "
        "145 °C at rated load), per Nidec/Leroy-Somer TN11. See config.py for "
        "the verbatim citations and PDF URLs."
    )

    verdicts = [
        f"MEASURED no-load input {p_no_load:.0f} W "
        f"(V={v_v:.0f}, I={i_a:.2f} A, PF={pf:.2f}) → all of it is loss "
        "because the shaft is uncoupled. This IS the constant loss "
        "(iron + friction + windage) — no assumptions.",
        f"PROJECTION to loaded operation at {load_factor*100:.0f} % of "
        f"nameplate: shaft output = {shaft_output_w:.0f} W, expected "
        f"current = {i_projected:.2f} A, R_hot (at {hot_winding_c:.0f} °C) "
        f"= {r_h:.3f} Ω → copper loss ≈ {projected_copper_w:.0f} W.",
        f"Projected TOTAL waste at {load_factor*100:.0f} % load: "
        f"constant {constant_loss_w:.0f} W + copper {projected_copper_w:.0f} "
        f"W = {projected_waste_w:.0f} W. Projected input "
        f"{projected_input_w:.0f} W → efficiency ≈ "
        f"{projected_eff*100:.0f} % ({band}).",
        f"At {hours_per_year} h/yr of typical use, projected energy waste "
        f"= {kwh_per_year:.0f} kWh/yr.",
    ]
    if band == "POOR":
        verdicts.append(
            # D-41 audit-fix #10: prior text pointed operators at "localised "
            # heating on T_cable vs T_fan/T_shaft" which contradicts D-40 (T_cable is baseline
            # hot in this rig — it sits over the winding-cable exit path).
            # Corrected to point at signals that ARE diagnostic in this rig.
            "POOR — projected efficiency below the healthy band. Likely "
            "causes for a well-rewound SP motor at this workshop: "
            "shorted turns (megger will show it, per D-39 — Meco-G reading "
            "in a healthy IEEE 43-2013 band rules them out), worn bearings "
            "adding drag (T_shaft shaft-end housing runs hot per D-40; hand-spin "
            "grinds; audible bearing rumble), air-gap eccentricity (radial "
            "rotor play per D-39; Sub-D vibration ratio elevated), or "
            "stuck centrifugal switch leaving the start capacitor connected "
            "(elevated I_NL/I_FL well above 0.35 healthy band). Order of "
            "checks: capacitor µF (±10 %), megger, hand-spin + radial-play, "
            "then bearing-listen.")
    elif band == "DEGRADED":
        verdicts.append(
            "DEGRADED — usable but the projected loss is above healthy. "
            "Flag for the customer.")

    return NoLoadWasteReport(
        v_v=round(v_v, 2), i_a=round(i_a, 3), pf=round(pf, 3),
        measured_no_load_input_w=round(p_no_load, 1),
        apparent_va=round(va, 1),
        reactive_var=round(var, 1),
        r_cold_ohm=round(r_cold_ohm, 4),
        r_hot_ohm=round(r_h, 4),
        hot_winding_c=round(hot_winding_c, 1),
        load_factor=round(load_factor, 3),
        i_rated_a=round(i_rated_a, 3),
        p_rated_kw=round(p_rated_kw, 3),
        constant_loss_w=round(constant_loss_w, 1),
        projected_load_current_a=round(i_projected, 3),
        projected_shaft_output_w=round(shaft_output_w, 1),
        projected_copper_loss_w=round(projected_copper_w, 1),
        projected_waste_w=round(projected_waste_w, 1),
        projected_input_w=round(projected_input_w, 1),
        projected_efficiency=round(projected_eff, 4),
        efficiency_band=band,
        assumed_hours_per_year=hours_per_year,
        projected_wasted_kwh_per_year=round(kwh_per_year, 1),
        method_note=method,
        verdicts=verdicts,
    )


def analyse_loaded(v_v: float, i_a: float, pf: float,
                    r_cold_ohm: float,
                    p_no_load_w: Optional[float],
                    t_hot_c: float,                  # D-168: no 40 °C stand-in default
                    hours_per_year: int = ASSUMED_HOURS_PER_YEAR,
                    p_in_w: Optional[float] = None,
                    r_cold_temp_c: Optional[float] = None,    # D-200
                    ) -> LoadedWasteReport:
    """Waste under load = I²R_hot (copper) + P_no_load (constant, IEEE 112
    Method-B). Estimated shaft output = P_in − waste, so efficiency follows.

    p_no_load_w may be None (no no-load run available yet). D-168 (R3/R8):
    the constant loss is then UNKNOWN — the copper loss is still reported,
    but total loss, output, efficiency and kWh are not computable
    (INSUFFICIENT_DATA). The old fallback assumed constant = copper and
    printed an efficiency built on that guess.

    p_in_w (D-41 audit-fix #12): prefer PZEM-direct P (raw CSV col 3) over
    V·I·PF; falls back to the old computation if the caller doesn't have it."""
    if p_in_w is not None and p_in_w > 0:
        p_in = float(p_in_w)
    else:
        p_in = max(v_v * i_a * pf, 0.0)
    va   = v_v * i_a
    var  = (max(va * va - p_in * p_in, 0.0)) ** 0.5
    r_h  = r_hot(r_cold_ohm, t_hot_c, _t_ref(r_cold_temp_c))
    cu_w = i_a * i_a * r_h
    if p_no_load_w is not None and p_no_load_w > 0:
        const_w = float(p_no_load_w)
        method = ("Loss segregation (EQ-12, IEEE Std 114-2010 §7): copper loss "
                   "I²R_hot with R_hot from the copper 234.5 temperature formula "
                   "(EQ-09) at the measured housing temp, constant loss from a "
                   "separate no-load run at rated voltage. Total loss = sum. This "
                   "shop uses this method because D-01 rules out a dynamometer.")
    else:
        const_w = None
        method = ("No no-load run was captured, so the constant loss (iron + "
                   "friction + windage) is NOT known. Only the copper loss is "
                   "reported; total loss and efficiency are not computable (D-168). "
                   "Run the no-load test.")
    # D-142: EQ-12 exactly — no clamp. Segregated losses above the measured
    # input are physically impossible (inconsistent / stale / mixed-
    # calibration inputs): efficiency, output and waste are NOT computable
    # and are stored as None with the reason, never as η = 0 (R3).
    total_w = None if const_w is None else cu_w + const_w
    out_w: Optional[float] = None
    eff: Optional[float] = None
    kwh: Optional[float] = None
    if p_in <= 0 or total_w is None:
        band = "INSUFFICIENT_DATA"
    elif total_w > p_in:
        band = "INCONSISTENT"
    else:
        out_w = p_in - total_w
        eff = out_w / p_in
        band = _band(eff)
        kwh = total_w * hours_per_year / 1000.0

    verdicts = [
        f"Input {p_in:.0f} W @ {v_v:.0f} V × {i_a:.2f} A × PF {pf:.2f} "
        f"→ apparent {va:.0f} VA (reactive {var:.0f} VAR).",
        f"Copper loss (I²R_hot) = {cu_w:.0f} W using R_hot={r_h:.3f} Ω "
        f"({r_cold_ohm:.3f} Ω cold → corrected for {t_hot_c:.0f} °C winding).",
    ]
    if p_no_load_w is not None:
        verdicts.append(
            f"Constant loss (from separate no-load run) = {const_w:.0f} W.")
    else:
        verdicts.append(
            "Constant loss unknown (no no-load run) → total loss and efficiency NOT computable.")
    if eff is not None and out_w is not None and kwh is not None:
        verdicts.append(
            f"Total loss ≈ {total_w:.0f} W → estimated shaft output {out_w:.0f} W "
            f"→ efficiency ≈ {eff*100:.0f} % ({band}).")
        verdicts.append(
            f"Projected energy waste at {hours_per_year} h/yr use: "
            f"{kwh:.0f} kWh/yr.")
    elif band == "INCONSISTENT":
        verdicts.append(
            f"Segregated losses {cu_w:.0f} W + {const_w:.0f} W = {total_w:.0f} W exceed the "
            f"measured input {p_in:.0f} W — the inputs are inconsistent (stale or mixed-"
            f"calibration readings, or a no-load run under different conditions). "
            f"Efficiency and annual waste are NOT computable.")
    elif total_w is not None:
        verdicts.append("No measured input power — efficiency and annual waste NOT computable.")
    if band == "POOR":
        verdicts.append(
            # D-41 audit-fix #10: replaced "check for localised heating on
            # T_cable vs T_fan/T_shaft" wording — T_cable is baseline hot per D-40, that
            # comparison would fire on every motor. Corrected to signals
            # that ARE diagnostic in this rig.
            "POOR — likely causes for a well-rewound SP motor at this "
            "workshop: shorted turns (megger reading in a healthy IEEE "
            "43-2013 band rules them out — D-39), worn bearings (T_shaft shaft-"
            "end housing runs hot per D-40; spin shaft by hand + listen "
            "for rumble), air-gap eccentricity (Sub-D vibration ratio "
            "elevated; radial rotor play), or stuck centrifugal switch "
            "leaving the start capacitor connected (start-cap current "
            "measured with clamp while motor runs — should be ~0 A).")
    elif band == "DEGRADED":
        verdicts.append(
            "DEGRADED — usable but wastes noticeable energy. Flag for the "
            "customer; recommend re-check next service interval.")

    return LoadedWasteReport(
        v_v=round(v_v, 2), i_a=round(i_a, 3), pf=round(pf, 3),
        input_power_w=round(p_in, 1),
        apparent_va=round(va, 1),
        reactive_var=round(var, 1),
        r_cold_ohm=round(r_cold_ohm, 4),
        r_hot_ohm=round(r_h, 4),
        t_hot_c=round(t_hot_c, 1),
        copper_loss_w=round(cu_w, 1),
        constant_loss_w=None if const_w is None else round(const_w, 1),
        total_loss_w=None if total_w is None else round(total_w, 1),
        waste_w=round(total_w, 1) if eff is not None else None,
        estimated_output_w=None if out_w is None else round(out_w, 1),
        efficiency=None if eff is None else round(eff, 4),
        efficiency_band=band,
        assumed_hours_per_year=hours_per_year,
        wasted_kwh_per_year=None if kwh is None else round(kwh, 1),
        method_note=method,
        verdicts=verdicts,
    )


# ─────────────────────────────────────────────────────────────────────────────
# D-182: uncoupled run (no pump / no shaft load) — the default for this rig.
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class UncoupledLossReport:
    """With the shaft uncoupled the output is zero, so ALL input power is loss
    and efficiency / annual waste are not defined. IEEE Std 114-2010 §7.4:
    "At no-load when slip is negligibly small, the input power minus the
    stator resistive loss is equal to the sum of the friction and windage
    loss and the core loss." Motor #1's operational run added I²R ON TOP of
    the no-load power (which already contains it): 191 + 411 W > 423 W."""
    run: str                             # "no-load" | "operational (uncoupled)"
    v_v: float
    i_a: float
    pf: Optional[float]
    input_power_w: float                 # = total loss (output is zero)
    apparent_va: float
    reactive_var: float
    r_cold_ohm: Optional[float]
    winding_temp_c: Optional[float]      # housing max — lower bound for the winding
    r_hot_ohm: Optional[float]
    stator_copper_w: Optional[float]     # I² · R(T)
    core_friction_windage_w: Optional[float]   # P_in − I²R  (IEEE 114 §7.4)
    p_rated_kw: Optional[float]
    specific_loss_w_per_kw: Optional[float]    # P_in / P_rated
    efficiency: None
    wasted_kwh_per_year: None
    verdicts: list
    r_cold_temp_c: Optional[float] = None     # D-200: temperature the cold R was read at

    def as_dict(self) -> dict:
        return asdict(self)


def analyse_uncoupled(v_v: float, i_a: float, pf: Optional[float],
                      p_in_w: Optional[float] = None,
                      r_cold_ohm: Optional[float] = None,
                      winding_temp_c: Optional[float] = None,
                      p_rated_kw: Optional[float] = None,
                      run: str = "no-load",
                      r_cold_temp_c: Optional[float] = None) -> UncoupledLossReport:
    if p_in_w is not None and isfinite(p_in_w):
        p_in = float(p_in_w)
    elif pf is not None and isfinite(pf):
        p_in = v_v * i_a * pf
    else:
        raise ValueError("INSUFFICIENT_DATA — no input power (P or PF) for the uncoupled run")
    va = v_v * i_a
    var = max(va * va - p_in * p_in, 0.0) ** 0.5
    r_h = (r_hot(r_cold_ohm, winding_temp_c, _t_ref(r_cold_temp_c))
           if r_cold_ohm and winding_temp_c is not None and isfinite(winding_temp_c) else None)
    p_cu = i_a * i_a * r_h if r_h is not None else None
    core = p_in - p_cu if p_cu is not None else None
    spec = p_in / p_rated_kw if p_rated_kw else None
    v = [f"Uncoupled {run}: shaft output is zero, so all {p_in:.0f} W input is loss "
         f"({v_v:.0f} V × {i_a:.2f} A, PF {pf if pf is None else round(pf, 2)}; "
         f"apparent {va:.0f} VA, reactive {var:.0f} var).",
         "Efficiency and annual waste are NOT defined for an uncoupled run (no shaft output)."]
    if spec is not None:
        v.append(f"Specific no-load loss = {p_in:.0f} W / {p_rated_kw:g} kW = {spec:.0f} W/kW "
                 "(ranked within the tested fleet; no standard band, R4).")
    if core is not None and core >= 0:
        v.append(f"Stator copper I²R = {i_a:.2f}² × {r_h:.3f} Ω = {p_cu:.0f} W "
                 f"(R read at {_t_ref(r_cold_temp_c):.1f} °C, corrected to {winding_temp_c:.1f} °C housing — "
                 f"lower bound for the winding); "
                 f"core + friction + windage = {p_in:.0f} − {p_cu:.0f} = {core:.0f} W (IEEE 114 §7.4).")
    elif core is not None:
        v.append(f"I²R ({p_cu:.0f} W) exceeds the input ({p_in:.0f} W) — inconsistent inputs; "
                 "core loss NOT computable.")
        core = None
    else:
        v.append("Loss split NOT computed — needs R_meas and a housing temperature.")
    return UncoupledLossReport(
        run=run, v_v=v_v, i_a=i_a, pf=pf, input_power_w=round(p_in, 1),
        apparent_va=round(va, 1), reactive_var=round(var, 1),
        r_cold_ohm=r_cold_ohm, winding_temp_c=winding_temp_c,
        r_hot_ohm=None if r_h is None else round(r_h, 4),
        stator_copper_w=None if p_cu is None else round(p_cu, 1),
        core_friction_windage_w=None if core is None else round(core, 1),
        p_rated_kw=p_rated_kw,
        specific_loss_w_per_kw=None if spec is None else round(spec, 1),
        efficiency=None, wasted_kwh_per_year=None, verdicts=v, r_cold_temp_c=r_cold_temp_c)
