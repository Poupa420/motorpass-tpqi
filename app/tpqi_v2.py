"""D-199: TPQI v2 — rewind equivalence test. ONE owner (R6) of the v2 verdict.

Why v1 is retired (DEVIATIONS_LOG D-199): its kernels/targets/weights had no
source, two different versions existed (report vs code), its sub-scores sat
pinned at 0/100, R_nominal was often the R_meas reading itself, and its only
promised validation (Spearman ρ with PI > 0.70) cannot run: every rewound
winding saturates the megger, and AR100-2025 §4.2.2 says PI may not apply to
random windings at all.

What v2 measures — the standard's own definition of rewind quality:
  * ANSI/EASA AR100-2025 §3.2  "The winding should maintain the same electrical
    characteristics as the original";  §3.6 wire area ≥ original;
    §3.1.1 core tested before burnout and after stripping, results compared.
  * EASA/AEMT (2003) Rewind Study: rewind quality = before/after losses;
    no-load test P_in − I²R = core + friction + windage (p. 1-14);
    "impossible to set rigid rules for core test acceptance" in absolute
    terms (p. 1-16) — compare against the same motor.
  * Tolerance τ: EASA/AEMT (2003) p. 1-5 — minimum efficiency corresponds to a
    loss difference of 20 % (NEMA) and 10 or 15 % (IEC) for motor-to-motor
    variation within one design. A rewind whose added loss stays inside that
    band is indistinguishable from manufacturing variation.

Verdict (rewound motor vs a MOTOR-SPECIFIC reference):
  FAIL           a safety gate failed (insulation; the speed gate is retired, D-208)
  NOT ASSESSABLE no motor-specific reference (pre-rewind test of the same unit,
                 a new unit of the same model, or OEM loss data) — R8
  EQUIVALENT     95 % upper bound of the rewind loss increase RLI ≤ τ
  DEGRADED       95 % lower bound of RLI > τ
  INCONCLUSIVE   the 95 % interval contains τ (test not precise enough)

RLI = (ΔP_cu,rated + ΔP_cfw) / L_ref                                  (EQ-40)
  ΔP_cu,rated = I_FL² · (R20 − R20,ref) · (234.5 + T_op)/(234.5 + 20)
  ΔP_cfw      = P_cfw − P_cfw,ref          (no-load core + friction + windage)
  L_ref       = P_N (1/η_ref − 1) if η_ref known, else the LOWER bound
                P_cfw,ref + I_FL²·R_ref,hot (omits rotor I²R and stray loss),
                which can only make RLI larger, i.e. never manufactures an
                EQUIVALENT verdict.
"""
from __future__ import annotations

import json
import statistics as st
from dataclasses import asdict, dataclass, field
from math import isfinite, sqrt
from pathlib import Path
from typing import Optional

from .config import IR_MIN_MOHM, TPQI_V2_LOSS_TOLERANCE, TPQI_V2_REFERENCE_FILE
from .loss_budget import stator_cu_w
from .uncertainty import u_r_multimeter

COPPER_T0 = 234.5            # IEEE 114 / IEEE 118 inferred zero-resistance temperature of copper, °C
PZEM_P_U_REL = 0.005 / sqrt(3)   # PZEM-004T V3.0 ±0.5 % power/current (manual §1.2.4) → rectangular
REFERENCE_SOURCES = ("pre_rewind_same_unit", "new_same_model_unit", "oem_datasheet")


def r_at_20c(r_ohm: float, t_c: float) -> float:
    """EQ-39: refer a copper winding resistance to 20 °C (IEEE 114 R(T))."""
    return r_ohm * (COPPER_T0 + 20.0) / (COPPER_T0 + t_c)


@dataclass
class Reference:
    """The motor-specific reference a rewind is judged against."""
    source: str                       # one of REFERENCE_SOURCES
    r20_ohm: Optional[float] = None   # same winding (main) at 20 °C
    p_cfw_w: Optional[float] = None   # no-load core + friction + windage, W
    v_v: Optional[float] = None       # supply voltage at which p_cfw was measured
    u_p_cfw_w: Optional[float] = None
    eta: Optional[float] = None       # rated-load efficiency (0–1), OEM / nameplate
    note: str = ""

    def __post_init__(self):
        if self.source not in REFERENCE_SOURCES:
            raise ValueError(f"reference source must be one of {REFERENCE_SOURCES}")


def load_reference(base: Path) -> Optional[Reference]:
    try:
        d = json.loads((Path(base) / TPQI_V2_REFERENCE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return Reference(**{k: d.get(k) for k in Reference.__dataclass_fields__ if k in d})


@dataclass
class TpqiV2Result:
    verdict: str
    reasons: list = field(default_factory=list)
    gates: dict = field(default_factory=dict)
    measured: dict = field(default_factory=dict)
    comparison: Optional[dict] = None
    tau: float = TPQI_V2_LOSS_TOLERANCE
    method: str = "D-199 rewind equivalence (AR100-2025 §3.2; EASA/AEMT 2003)"

    def as_dict(self) -> dict:
        return asdict(self)


def _gate_insulation(ir_1min_mohm: Optional[float]) -> dict:
    if ir_1min_mohm is None:
        return {"state": "NOT_ASSESSED", "why": "no insulation-resistance reading"}
    ok = ir_1min_mohm >= IR_MIN_MOHM
    return {"state": "PASS" if ok else "FAIL", "ir_1min_mohm": ir_1min_mohm, "min_mohm": IR_MIN_MOHM,
            "why": f"IR1min {ir_1min_mohm:g} MΩ {'≥' if ok else '<'} {IR_MIN_MOHM:g} MΩ "
                   "(AR100-2025 Table 4-2, ref IEEE 43 Table 3)"}


def compute_tpqi_v2(*, ir_1min_mohm: Optional[float], n0_rpm: Optional[float],
                    p_rated_kw: Optional[float], i_rated_a: Optional[float],
                    speed_rpm: Optional[float], f_rated_hz: Optional[float],
                    r_cold_ohm: Optional[float], r_cold_temp_c: Optional[float],
                    p_cfw_w: Optional[float], u_p_cfw_w: Optional[float],
                    v_noload_v: Optional[float], t_op_c: Optional[float],
                    reference: Optional[Reference]) -> TpqiV2Result:
    reasons: list[str] = []
    # D-208 (R12): the no-load speed gate (AR100-2025 §4.5.1) needs a speed sensor;
    # none exists, so the gate is RETIRED, not left permanently "not assessed".
    gates = {"insulation": _gate_insulation(ir_1min_mohm)}
    reasons.append("No-load speed gate (AR100-2025 §4.5.1) not applied — no speed sensor on this bench (R12).")
    measured: dict = {"p_cfw_w": p_cfw_w, "u_p_cfw_w": u_p_cfw_w, "v_noload_v": v_noload_v}
    r20 = u_r20 = None
    if r_cold_ohm:
        t = r_cold_temp_c if r_cold_temp_c is not None else 20.0
        if r_cold_temp_c is None:
            reasons.append("Cold-R temperature not recorded — taken as 20 °C.")
        r20 = r_at_20c(r_cold_ohm, t)
        u_r20 = u_r_multimeter(r_cold_ohm) * r20 / r_cold_ohm
        measured.update({"r_cold_ohm": r_cold_ohm, "r_cold_temp_c": t, "r20_ohm": round(r20, 4),
                         "u_r20_ohm": round(u_r20, 4)})
    if p_cfw_w is not None and p_rated_kw:
        measured["specific_cfw_w_per_kw"] = round(p_cfw_w / p_rated_kw, 1)

    if any(g["state"] == "FAIL" for g in gates.values()):
        reasons += [g["why"] for g in gates.values() if g["state"] == "FAIL"]
        return TpqiV2Result("FAIL", reasons, gates, measured)
    if reference is None:
        reasons.append("No motor-specific reference (pre-rewind test of this unit, a new unit of the "
                       "same model, or OEM loss data). AR100-2025 §3.2 judges a rewind against the "
                       "ORIGINAL winding; generic per-kW tables vary ≥ 30 % between makers and cannot "
                       "resolve a rewind defect (R8).")
        return TpqiV2Result("NOT ASSESSABLE", reasons, gates, measured)

    missing = [n for n, v in (("R20", r20), ("R20_ref", reference.r20_ohm), ("P_cfw", p_cfw_w),
                              ("P_cfw_ref", reference.p_cfw_w), ("I_FL", i_rated_a),
                              ("P_N", p_rated_kw)) if v is None]
    if missing:
        reasons.append(f"Comparison not computable — missing {', '.join(missing)}.")
        return TpqiV2Result("NOT ASSESSABLE", reasons, gates, measured)

    assert r20 is not None and p_cfw_w is not None and i_rated_a and p_rated_kw  # narrowed above
    t_op = t_op_c if t_op_c is not None else 20.0
    k_t = (COPPER_T0 + t_op) / (COPPER_T0 + 20.0)
    d_r = r20 - reference.r20_ohm
    d_pcu = stator_cu_w(i_rated_a, d_r, t_op)          # D-211: one owner of I²R(T)
    d_pcfw = p_cfw_w - reference.p_cfw_w
    # voltage mismatch: core loss ∝ V² at most → worst-case 2·|ΔV|/V of P_cfw, rectangular
    u_v = 0.0
    if v_noload_v and reference.v_v:
        u_v = abs(p_cfw_w) * 2 * abs(v_noload_v - reference.v_v) / reference.v_v / sqrt(3)
    if reference.eta:
        l_ref = p_rated_kw * 1000.0 * (1.0 / reference.eta - 1.0)
        l_note = "L_ref from reference efficiency"
    else:
        l_ref = reference.p_cfw_w + stator_cu_w(i_rated_a, reference.r20_ohm, t_op)
        l_note = "L_ref LOWER bound (no rotor I²R / stray) — conservative"
    u_ref_r = u_r_multimeter(reference.r20_ohm)
    u_dpcu = i_rated_a ** 2 * k_t * sqrt((u_r20 or 0.0) ** 2 + u_ref_r ** 2)
    u_dpcfw = sqrt((u_p_cfw_w or 0.0) ** 2 + (reference.u_p_cfw_w or 0.0) ** 2 + u_v ** 2)
    rli = (d_pcu + d_pcfw) / l_ref
    u_rel_unit = TPQI_V2_LOSS_TOLERANCE / sqrt(3) if reference.source == "new_same_model_unit" else 0.0
    u_rli = sqrt((u_dpcu ** 2 + u_dpcfw ** 2) / l_ref ** 2 + u_rel_unit ** 2)
    lo, hi = rli - 1.96 * u_rli, rli + 1.96 * u_rli
    tau = TPQI_V2_LOSS_TOLERANCE
    verdict = "EQUIVALENT" if hi <= tau else ("DEGRADED" if lo > tau else "INCONCLUSIVE")
    comparison = {"reference": asdict(reference), "delta_r20_pct": round(100 * d_r / reference.r20_ohm, 2),
                  "delta_p_cu_rated_w": round(d_pcu, 1), "delta_p_cfw_w": round(d_pcfw, 1),
                  "l_ref_w": round(l_ref, 1), "l_ref_note": l_note, "t_op_c": t_op,
                  "rli": round(rli, 4), "u_rli": round(u_rli, 4), "rli_ci95": [round(lo, 4), round(hi, 4)],
                  "unit_to_unit_u": round(u_rel_unit, 4)}
    reasons.append(f"RLI = {100*rli:.1f} % (95 % CI {100*lo:.1f} … {100*hi:.1f} %) vs τ = {100*tau:.0f} % "
                   "(EASA/AEMT 2003: IEC loss tolerance).")
    if any(g["state"] == "NOT_ASSESSED" for g in gates.values()):
        reasons += [f"{k}: {g['why']}" for k, g in gates.items() if g["state"] == "NOT_ASSESSED"]
    return TpqiV2Result(verdict, reasons, gates, measured, comparison)


def _j(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _num(x) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if isfinite(v) else None


def no_load_loss_with_u(base: Path) -> tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    """(P_cfw mean, u, V, T_op) from the uncoupled loss reports (D-182/D-200).
    u combines PZEM accuracy on P and on I²R with the run-to-run spread
    (Type A) when both the no-load and the long uncoupled run exist."""
    reps = [r for r in (_j(base / "noload_loss.json"), _j(base / "operational_loss.json"))
            if _num(r.get("core_friction_windage_w")) is not None]
    if not reps:
        return None, None, None, None
    vals = [float(r["core_friction_windage_w"]) for r in reps]
    p_in = st.mean(float(r["input_power_w"]) for r in reps)
    p_cu = st.mean(float(r.get("stator_copper_w") or 0.0) for r in reps)
    r_c = _num(reps[0].get("r_cold_ohm")) or 0.0
    u_inst = sqrt((p_in * PZEM_P_U_REL) ** 2 + (p_cu * 2 * PZEM_P_U_REL) ** 2
                  + ((p_cu * u_r_multimeter(r_c) / r_c) if r_c else 0.0) ** 2)
    u_a = st.stdev(vals) / sqrt(len(vals)) if len(vals) >= 2 else 0.0
    # D-212 (D-206 finding): the cycling steady tails are a third run of the same
    # quantity; the mean stays on the two loss reports, but u is at least half the
    # spread over every run available (#3: 205.4 / 196.7 W was hidden by ± 0.7 W).
    spread = vals + [x for x in (_cycling_tail_cfw(base, r_c, reps),) if x is not None]
    u_spread = (max(spread) - min(spread)) / 2.0 if len(spread) >= 2 else 0.0
    t_op = max((_num(r.get("winding_temp_c")) for r in reps if _num(r.get("winding_temp_c")) is not None),
               default=None)
    return round(st.mean(vals), 1), round(max(sqrt(u_inst ** 2 + u_a ** 2), u_spread), 1), \
        round(st.mean(float(r["v_v"]) for r in reps), 1), t_op


def _cycling_tail_cfw(base: Path, r_cold: float, reps: list) -> Optional[float]:
    """P_in − I²R(T) over the last 10 s of every cycling ON phase (I > 0.5 A),
    medians; R(T) at the probe maximum, from the cold R at its recorded temperature."""
    import csv
    try:
        rows = list(csv.DictReader((base / "raw_cycling.csv").open()))
    except OSError:
        return None
    on = [r for r in rows if (_num(r.get("I")) or 0) > 0.5 and _num(r.get("t_on_s")) is not None]
    tails = []
    for c in {r.get("cycle") for r in on}:
        cyc = [r for r in on if r.get("cycle") == c]
        t_end = max(float(r["t_on_s"]) for r in cyc)
        tails += [r for r in cyc if float(r["t_on_s"]) >= t_end - 10.0]
    if len(tails) < 10 or not r_cold:
        return None
    temps = [_num(r.get(k)) for r in tails for k in ("T_fan", "T_shaft", "T_cable")]
    temps = [t for t in temps if t is not None and -20 < t < 200]
    if not temps:
        return None
    from .power_analysis import r_hot
    t_c = cold_r_temp(base)
    rh = r_hot(r_cold, max(temps), 20.0 if t_c is None else t_c)
    P = st.median(float(r["P"]) for r in tails if _num(r.get("P")) is not None)
    i = st.median(float(r["I"]) for r in tails)
    return P - i * i * rh


def cold_r_temp(base: Path) -> Optional[float]:
    """Median of the probe temperatures recorded when R was entered (D-154)."""
    t = (_j(base / "raw_resistance.json").get("temps_at_entry_c") or {})
    xs = [v for k, v in t.items() if k != "TAMB" and _num(v) is not None]
    return round(st.median(xs), 2) if xs else None


def tpqi_v2_for_folder(base: Path) -> TpqiV2Result:
    base = Path(base)
    npl, pi, rr, summ = (_j(base / n) for n in ("nameplate.json", "pi_test.json",
                                                "raw_resistance.json", "summary.json"))
    n0 = None                         # D-208: no speed sensor (R12)
    p_cfw, u_cfw, v_nl, t_op = no_load_loss_with_u(base)
    return compute_tpqi_v2(
        ir_1min_mohm=_num(pi.get("r_1min_mohm")), n0_rpm=n0,
        p_rated_kw=_num(npl.get("p_rated_kw")), i_rated_a=_num(npl.get("i_rated_a")),
        speed_rpm=_num(npl.get("speed_rpm")), f_rated_hz=_num(npl.get("f_rated_hz")),
        r_cold_ohm=_num(rr.get("R_meas_ohm")), r_cold_temp_c=cold_r_temp(base),
        p_cfw_w=p_cfw, u_p_cfw_w=u_cfw, v_noload_v=v_nl, t_op_c=t_op,
        reference=load_reference(base))


def reference_from_folder(base: Path, source: str, note: str = "") -> Reference:
    """Build a Reference from another motor folder tested on this rig (the
    same unit before rewind, or a new unit of the same model)."""
    base = Path(base)
    rr = _j(base / "raw_resistance.json")
    r = _num(rr.get("R_meas_ohm"))
    t = cold_r_temp(base)
    p_cfw, u_cfw, v_nl, _ = no_load_loss_with_u(base)
    eff = _num(_j(base / "nameplate.json").get("eff_nameplate_pct"))
    return Reference(source=source, r20_ohm=None if r is None else round(r_at_20c(r, t if t is not None else 20.0), 4),
                     p_cfw_w=p_cfw, v_v=v_nl, u_p_cfw_w=u_cfw, eta=None if not eff else eff / 100.0,
                     note=note or f"from {base.name}")
