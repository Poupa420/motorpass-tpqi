"""D-211/D-212 — the ONE owner of the loss budget, the energy figures and the
within-class ranking (R6). No efficiency % anywhere (R12).

Budget per motor (EQ-43, EQ-44):
  headline   no-load rotational loss, STRICT lower bound (app.noload_sweep.separate):
             from the variac sweep when it exists, else from the direct-mains
             no-load runs (each run is one top point; the LOWER run is taken)
  P_cu1      rated stator copper ESTIMATE = I_N² · R(T_spec), T_spec from IEEE
             112-2004 Table 1 (opened). NEVER added to the lower bound (D-219,
             owner's amendment 1): a pump that runs below I_N or a winding below
             T_spec has LESS copper loss, so I_N and T_spec push the figure UP.
             The topology note says how good the estimate is (cap-start / split-
             phase: line current = main current; PSC / cap-run: aux I²R missing).
  rotor I²R (load slip), stray-load loss: null — not measurable on this bench.
Energy (EQ-45): kWh/yr = loss × h/yr; TL = kWh × tariff; USD = TL / (TL per USD).
Ranking: only within the same nameplate kW (R4), on the R-free measured anchor
(total no-load P_in — energy_report); excess over the
class-best motor (NOT attributed to the rewind); a class of one has "no peer".
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional, Sequence

from .config import IEEE112_SPECIFIED_TEMP_C
from .noload_sweep import SweepPoint, separate

COPPER_T0 = 234.5     # IEEE 114-2010 Eq (3) copper constant (same as tpqi_v2 / power_analysis)
MAIN_IS_LINE = {"cap_start": True, "split_phase": True, "PSC": False, "cap_start_cap_run": False}
NOT_MEASURABLE = "not measurable on this bench (no load, no dynamometer, no locked-rotor test — R12)"


def stator_cu_w(i_a: float, r20_ohm: float, t_c: float) -> float:
    """Stator I²R at winding temperature t_c from R referred to 20 °C (one owner)."""
    return i_a * i_a * r20_ohm * (COPPER_T0 + t_c) / (COPPER_T0 + 20.0)


def rated_copper_estimate(i_rated_a: Optional[float], r_cold_ohm: Optional[float],
                          r_cold_temp_c: Optional[float], insulation_class: Optional[str]
                          ) -> tuple[Optional[float], Optional[float], str]:
    """EQ-43. Unknown class → the LOWEST table temperature (75 °C, class A), so the
    estimate can only be low."""
    if not i_rated_a or not r_cold_ohm:
        return None, None, "INSUFFICIENT DATA — needs nameplate I_N and the cold R"
    cls = (insulation_class or "").strip().upper()
    t = IEEE112_SPECIFIED_TEMP_C.get(cls, min(IEEE112_SPECIFIED_TEMP_C.values()))
    t_cold = 20.0 if r_cold_temp_c is None else float(r_cold_temp_c)
    r20 = r_cold_ohm * (COPPER_T0 + 20.0) / (COPPER_T0 + t_cold)
    src = (f"IEEE 112-2004 Table 1 specified temperature {t:.0f} °C (class {cls or 'unknown → A'}), "
           "applied to single-phase by analogy")
    return round(stator_cu_w(i_rated_a, r20, t), 1), t, src


def main_is_line_current(topology: Optional[str]) -> Optional[bool]:
    return MAIN_IS_LINE.get(topology) if topology else None


def topology_conflict(topology: Optional[str], run_cap_measured_uf: Optional[float]) -> Optional[str]:
    """D-230 (2026-12-02 audit): a capacitor-START or split-phase motor has no run capacitor.
    If one was measured, the recorded topology contradicts the motor (motors #2/#3 of
    2026-10-24: 'cap_start' with 45.4 / 13.7 uF run capacitors). The line-current = main-
    current assumption is then unsafe, so callers must treat it as unknown."""
    if topology in ("cap_start", "split_phase") and run_cap_measured_uf and run_cap_measured_uf > 0:
        return (f"topology recorded as {topology!r} but a run capacitor of {run_cap_measured_uf:g} uF was measured — "
                "PSC or cap-start-cap-run likely; confirm at the shop")
    return None


@dataclass
class LossBudget:
    motor: str
    p_rated_kw: Optional[float]
    source: str
    label: str
    anchor_p_in_w: Optional[float]
    rotational_best_w: Optional[float]
    rotational_strict_w: Optional[float]
    p_fw_w: Optional[float]
    p_fw_status: str
    p_core_bf_w: Optional[float]
    p_cu1_estimate_w: Optional[float]
    p_cu1_t_spec_c: Optional[float]
    p_cu1_in_bound: bool
    p_cu1_note: str
    lower_bound_w: Optional[float]
    lower_bound_w_per_kw: Optional[float]
    meter_phase_check: str = ""                 # D-222: DONE (|Δφ| …) / NOT DONE (sensitivity)
    meter_phase_term_w: Optional[float] = None  # Q·|Δφ|max subtracted from the bound
    sensitivity_w_per_deg: Optional[float] = None
    rotor_copper_w: None = None
    rotor_copper_reason: str = NOT_MEASURABLE
    stray_load_w: None = None
    stray_load_reason: str = NOT_MEASURABLE
    notes: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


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
    return v if math.isfinite(v) else None


def budget_for_folder(base: Path) -> LossBudget:
    from .tpqi_v2 import cold_r_temp
    base = Path(base)
    npl = _j(base / "nameplate.json")
    r_cold = _num(_j(base / "raw_resistance.json").get("R_meas_ohm"))
    t_cold = cold_r_temp(base)
    ins = npl.get("insulation_class") or None
    p_kw = _num(npl.get("p_rated_kw"))
    notes: list[str] = []
    sw = (_j(base / "noload_sweep.json").get("separation") or {})
    if sw.get("headline_lower_bound_w") is not None or sw.get("p_in_top_w") is not None:
        source = f"variac sweep (noload_sweep.json, V_top {sw.get('v_top_v')} V)"
        anchor, strict = _num(sw.get("p_in_top_w")), _num(sw.get("headline_lower_bound_w"))
        top = (_num(sw.get("v_top_v")), _num(sw.get("i_top_a")), anchor)
        best, p_fw = _num(sw.get("rotational_best_w")), _num(sw.get("p_fw_w"))
        fw_status, core_bf = sw.get("p_fw_status", ""), _num(sw.get("p_core_bf_w"))
        label = sw.get("label", "")
        notes += list(sw.get("notes") or [])
    else:
        seps = []
        for name in ("noload_loss.json", "operational_loss.json"):
            d = _j(base / name)
            v, i, p, t = (_num(d.get(k)) for k in ("v_v", "i_a", "input_power_w", "winding_temp_c"))
            if None in (v, i, p):
                continue
            seps.append((name, separate([SweepPoint(v, i, p, t if t is not None else float("nan"))],  # type: ignore[arg-type]
                                        r_cold_ohm=r_cold, r_cold_temp_c=t_cold,
                                        v_rated=_num(npl.get("v_rated_v")), insulation_class=ins)))
        if not seps:
            return LossBudget(base.name, p_kw, "none", "", None, None, None, None, "REFUSED: no run",
                              None, None, None, False, "", None, None,
                              notes=["INSUFFICIENT DATA — no sweep and no uncoupled run (R8)"])
        key = [(s.headline_lower_bound_w if s.headline_lower_bound_w is not None else math.inf, n, s)
               for n, s in seps]
        _, name, s = min(key, key=lambda k: k[0])
        source = (f"direct-mains no-load runs (no sweep yet): lower of {len(seps)} run(s) = {name}")
        anchor = min(x.p_in_top_w for _, x in seps if x.p_in_top_w is not None)
        strict, best, label = s.headline_lower_bound_w, s.rotational_best_w, s.label
        top = (s.v_top_v, s.i_top_a, s.p_in_top_w)
        p_fw, fw_status, core_bf = None, "REFUSED: no variac sweep — split needs ≥ 4 voltages", None
        notes += s.notes
    cu, t_spec, cu_src = rated_copper_estimate(_num(npl.get("i_rated_a")), r_cold, t_cold, ins)
    insp = _j(base / "inspection.json")
    topo = (insp.get("answers") or {}).get("topology")
    line = main_is_line_current(topo)
    conflict = topology_conflict(topo, _num((insp.get("numeric") or {}).get("run_cap_measured_uf")))
    if conflict:
        line = None                           # D-230: do not trust the label
        notes.append("INCONSISTENT TOPOLOGY: " + conflict)
    in_bound = False          # D-219: an estimate at I_N and T_spec cannot enter a LOWER bound
    if cu is None:
        cu_note = cu_src
    else:
        topo_note = ("running line current = main-winding current" if line else
                     "the aux branch carries current in running and its I²R is left out" if line is False
                     else (conflict or "topology not recorded"))
        cu_note = (f"{cu_src}; topology {topo or 'unknown'}: {topo_note}. ESTIMATE at rated current — the "
                   "pump may run below I_N and the winding below T_spec, so it is NOT part of the lower bound (D-219)")
    # D-222 (court 2026-11-18, condition 1): meter phase error at the motor's low PF.
    from .meter_check import latest_check, phase_term_w
    chk = latest_check(base.parent.parent)
    sens = term = None
    if None not in top:
        sens = round(phase_term_w(top[0], top[1], top[2], math.radians(1.0)), 1)   # type: ignore[arg-type]
    if chk and None not in top:
        term = round(phase_term_w(top[0], top[1], top[2], chk["dphi_max_rad"]), 1)  # type: ignore[arg-type]
        phase = (f"DONE {chk.get('dated', '')[:10]}: |Δφ| ≤ {chk['dphi_max_deg']}° (motor run capacitor, "
                 f"D-222) → {term} W subtracted")
    else:
        phase = (f"NOT DONE — the PZEM was not checked at low PF (court 2026-11-18). Each 1° of meter "
                 f"phase error moves this bound by {sens} W. Check: motor run capacitor alone (D-222).")
    base_lb = None if strict is None else strict - (term or 0.0)
    lb = None if base_lb is None else round(base_lb + (cu if in_bound and cu else 0.0), 1)
    return LossBudget(base.name, p_kw, source, label, anchor, best, strict, p_fw, fw_status, core_bf,
                      cu, t_spec, in_bound, cu_note, lb,
                      None if lb is None or not p_kw else round(lb / p_kw, 1), notes=notes,
                      meter_phase_check=phase, meter_phase_term_w=term, sensitivity_w_per_deg=sens)


def energy(loss_w: Optional[float], *, hours_per_year: Optional[float], hours_source: str,
           tariff_tl_per_kwh: Optional[float], tariff_source: str,
           tl_per_usd: Optional[float] = None, fx_source: str = "") -> dict:
    """EQ-45. A missing input → INSUFFICIENT DATA for what depends on it (R8)."""
    per_1000h = {"kwh": None if loss_w is None else round(loss_w, 1),
                 "tl": None if (loss_w is None or not tariff_tl_per_kwh) else round(loss_w * tariff_tl_per_kwh, 1)}
    out = {"loss_w": loss_w, "per_1000_running_hours": per_1000h,
           "hours_per_year": hours_per_year, "hours_source": hours_source,
           "tariff_tl_per_kwh": tariff_tl_per_kwh, "tariff_source": tariff_source,
           "tl_per_usd": tl_per_usd, "fx_source": fx_source,
           "kwh_per_year": None, "tl_per_year": None, "usd_per_year": None, "status": ""}
    if loss_w is None or not hours_per_year:
        out["status"] = "INSUFFICIENT DATA — needs the loss and the running hours per year"
        return out
    kwh = loss_w * hours_per_year / 1000.0
    out["kwh_per_year"] = round(kwh, 1)
    if tariff_tl_per_kwh:
        out["tl_per_year"] = round(kwh * tariff_tl_per_kwh, 1)
        if tl_per_usd:
            out["usd_per_year"] = round(kwh * tariff_tl_per_kwh / tl_per_usd, 1)
    out["status"] = ("watt bound × hours entered — a lower bound only when the hours are this customer's "
                     "own; per_1000_running_hours is the bound without any hours assumption (court 2026-11-18)")
    return out


def rank_within_class(rows: Sequence[tuple[str, Optional[float], Optional[float]]]) -> dict:
    """rows: (motor, p_rated_kw, value_w). Rank only within the same kW (R4)."""
    out: dict = {}
    classes: dict = {}
    for m, kw, lb in rows:
        if kw is None or lb is None:
            out[m] = {"class_kw": kw, "rank": None, "class_n": None, "excess_over_class_best_w": None,
                      "note": "INSUFFICIENT DATA — no kW or no loss bound"}
            continue
        classes.setdefault(kw, []).append((lb, m))
    for kw, lst in classes.items():
        lst.sort()
        best = lst[0][0]
        for k, (lb, m) in enumerate(lst, 1):
            out[m] = {"class_kw": kw, "rank": k, "class_n": len(lst),
                      "excess_over_class_best_w": round(lb - best, 1) if len(lst) > 1 else None,
                      "note": ("excess no-load input over the class-best motor — NOT attributed to the "
                               "rewind (needs the same motor before rewinding, or a twin)" if len(lst) > 1
                               else "no peer of the same kW tested — no comparison")}
    return out


def seeded_fault_check(*, p0_w: float, v0_v: float, i0_a: float,
                       p1_w: float, v1_v: float, i1_a: float, pf1: Optional[float],
                       delta_r_ohm: float, rotational_w: Optional[float],
                       u_run_w: float = 0.0) -> dict:
    """D-215 (EQ-48): a measured wire ΔR in series with the main winding must raise
    the input by I₁²·ΔR, less the core-loss drop from the lower motor voltage.
    Motor voltage ≈ V₁ − I₁·ΔR·PF₁ (in-phase drop). The core term is bounded by
    the rotational loss scaled with V² and enters u as a rectangular half-width
    (no sweep slope assumed). PASS when |ΔP_meas − ΔP_pred| ≤ 2u."""
    from .config import PZEM_ACCURACY_FRAC
    from .uncertainty import u_r_multimeter
    pf = pf1 if pf1 and 0 < pf1 <= 1 else 1.0
    v_m1 = v1_v - i1_a * delta_r_ohm * pf
    cu = i1_a * i1_a * delta_r_ohm
    core_drop = (rotational_w * max(0.0, 1 - (v_m1 / v0_v) ** 2)) if rotational_w and v0_v else 0.0
    pred = cu - core_drop / 2.0            # mid-point of [cu − core_drop, cu]
    meas = p1_w - p0_w
    u = math.sqrt((PZEM_ACCURACY_FRAC * p0_w / math.sqrt(3)) ** 2 + (PZEM_ACCURACY_FRAC * p1_w / math.sqrt(3)) ** 2
                  + (i1_a * i1_a * u_r_multimeter(delta_r_ohm)) ** 2 + (core_drop / 2 / math.sqrt(3)) ** 2
                  + u_run_w ** 2)
    ok = abs(meas - pred) <= 2 * u
    return {"delta_r_ohm": delta_r_ohm, "dp_measured_w": round(meas, 2), "dp_predicted_w": round(pred, 2),
            "i2_dr_w": round(cu, 2), "core_drop_bound_w": round(core_drop, 2), "u_w": round(u, 2),
            "verdict": "PASS — copper-loss path confirmed within 2u" if ok else
                       "FAIL — measured rise differs from I²ΔR by more than 2u",
            "signal_to_u": round(cu / u, 2) if u else None,
            "note": "a signal_to_u below 3 means the wire was too short to test the path"}
