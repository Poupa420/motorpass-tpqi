"""Condition tracking: compare a session with the motor's OWN baseline (plan §5.4, D-233).

Verdict per feature: CONSISTENT / CHANGED / NOT COMPARABLE / INSUFFICIENT DATA.
No diagnosis wording anywhere: the output says what changed, never why.
"""

from __future__ import annotations

import math

from app.config import COPPER_REF_TEMP_C, IR_MIN_MOHM, PZEM_ACCURACY_FRAC

K = 2.0             # coverage factor (UNSOURCED, plan §5.4; logged D-233)
SAME_V_TOL = 3.0    # V (UNSOURCED, same as tpqi_reports)
SAME_T_TOL = 5.0    # K: R compared raw only if the winding was within 5 K, else referred to 20 °C
COPPER_K = 234.5    # IEEE 114-2010 Eq (3), as in app/tpqi.py

ELECTRICAL = ("p_in_w", "i_a", "pf", "i_over_in")
VIBRATION = ("vib_rms_mg", "vib_em_share")
LABEL = {"p_in_w": "Input power (no load)", "i_a": "Current", "pf": "Power factor", "i_over_in": "Current / nameplate",
         "r_cold_ohm": "Winding resistance", "ir_1min_mohm": "Insulation resistance", "run_cap_uf": "Run capacitor",
         "vib_rms_mg": "Vibration level", "vib_em_share": "Magnetic share of vibration",
         "t_cable_rise_k": "Housing warm-up", "sat_exponent": "Saturation exponent", "mains_v": "Supply voltage"}


def _val(f: dict | None):
    return None if not f or f.get("value") is None else float(f["value"])


def _instr_u(key: str, value: float, same_meter: bool) -> float:
    if key in ("p_in_w", "i_a", "mains_v", "i_over_in"):
        # Same meter: its 0.5 % accuracy is a shared systematic and cancels; different meter: it does not.
        return 0.0 if same_meter else abs(value) * PZEM_ACCURACY_FRAC
    if key == "pf":
        return 0.01 / math.sqrt(3)           # display resolution 0.01, rectangular
    if key == "r_cold_ohm":
        return 0.1 / math.sqrt(3)            # two-wire multimeter resolution 0.1 Ω
    if key == "run_cap_uf":
        return 0.1 / math.sqrt(3)            # display resolution 0.1 µF (meter accuracy UNKNOWN)
    return 0.0


def _gate(key: str, cb: dict, cn: dict) -> str | None:
    """Reason the feature is NOT COMPARABLE, or None."""
    running = key in ELECTRICAL or key in VIBRATION or key in ("t_cable_rise_k", "sat_exponent")
    for c in ("coupling", "station") if running else ():
        if cb.get(c) != cn.get(c):
            return f"{c} differs ({cb.get(c)} → {cn.get(c)})"
    if key in VIBRATION:
        for c in ("mounting", "vib_position"):
            if cb.get(c) != cn.get(c):
                return f"{c} differs ({cb.get(c)} → {cn.get(c)})"
    if key in ELECTRICAL and key != "i_a":
        vb, vn = cb.get("mains_v"), cn.get("mains_v")
        if vb is None or vn is None:
            return "supply voltage not recorded"
        if abs(vb - vn) > SAME_V_TOL:
            return f"supply voltage differs by {abs(vb - vn):.1f} V (> {SAME_V_TOL:g} V)"
    if key == "t_cable_rise_k":
        if cb.get("run_length_s") != cn.get("run_length_s"):
            return "run length differs"
    return None


def _i_at_ref(fb: dict, fn: dict, cb: dict, cn: dict) -> tuple[float | None, str | None, str]:
    """Current referred to the baseline voltage with the motor's OWN saturation exponent, if known."""
    vb, vn = cb.get("mains_v"), cn.get("mains_v")
    i = _val(fn.get("i_a"))
    if vb is None or vn is None or i is None:
        return None, "supply voltage not recorded", ""
    if abs(vb - vn) <= SAME_V_TOL:
        return i, None, ""
    n = _val(fb.get("sat_exponent")) or _val(fn.get("sat_exponent"))
    if n is None:
        return None, f"supply voltage differs by {abs(vb - vn):.1f} V and this motor's V–I law is not measured", ""
    return i * (vb / vn) ** n, None, f"referred to {vb:.1f} V with the motor's own exponent n = {n:.2f}"


def _r20(f: dict | None, t: float | None) -> float | None:
    r = _val(f)
    return None if r is None or t is None else r * (COPPER_K + COPPER_REF_TEMP_C) / (COPPER_K + t)


def compare_sessions(base: dict, new: dict) -> dict:
    fb, fn = base["features"], new["features"]
    cb, cn = base.get("conditions", {}), new.get("conditions", {})
    same_meter = bool(cb.get("meter_id")) and cb.get("meter_id") == cn.get("meter_id")
    rows = []
    for key in sorted(set(fb) & set(fn)):
        if key == "mains_v":
            continue
        b, n = _val(fb[key]), _val(fn[key])
        row = {"feature": key, "label": LABEL.get(key, key), "unit": fn[key].get("unit", ""), "baseline": b, "new": n}
        note = ""
        if b is None or n is None:
            row.update(verdict="INSUFFICIENT DATA", reason="not measured in one of the sessions")
            rows.append(row)
            continue
        reason = _gate(key, cb, cn)
        if key == "i_a" and reason is None:
            n, reason, note = _i_at_ref(fb, fn, cb, cn)
            row["new"] = n
        if key == "r_cold_ohm" and reason is None:
            tb, tn = cb.get("winding_temp_c"), cn.get("winding_temp_c")
            if tb is None or tn is None:
                reason = "winding temperature at the resistance reading not recorded"
            elif abs(tb - tn) > SAME_T_TOL:
                b, n, note = _r20(fb[key], tb), _r20(fn[key], tn), "both referred to 20 °C (IEEE 114 Eq 3)"
                row.update(baseline=b, new=n)
        if key == "ir_1min_mohm":
            reason = "insulation resistance depends on temperature and humidity: trend only"
            row["check"] = "PASS" if (n or 0) >= IR_MIN_MOHM else f"BELOW {IR_MIN_MOHM:g} MΩ (IEEE 43 minimum)"
        if reason:
            row.update(verdict="NOT COMPARABLE", reason=reason)
            rows.append(row)
            continue
        ub, un = fb[key].get("u"), fn[key].get("u")
        if ub is None or un is None:
            row.update(verdict="INSUFFICIENT DATA", reason="no repeatability estimate for one session")
            rows.append(row)
            continue
        assert n is not None and b is not None
        uc = math.sqrt(ub ** 2 + un ** 2 + _instr_u(key, b, same_meter) ** 2 + _instr_u(key, n, same_meter) ** 2)
        d = n - b
        row.update(delta=d, u_c=uc, verdict="CHANGED" if uc > 0 and abs(d) > K * uc else "CONSISTENT",
                   reason=f"|Δ| {'>' if abs(d) > K * uc else '≤'} {K:g}·u_c ({K * uc:.3g} {row['unit']})"
                   + (f"; {note}" if note else ""))
        rows.append(row)
    verdicts = {r["verdict"] for r in rows}
    overall = ("CHANGED" if "CHANGED" in verdicts else
               "CONSISTENT" if "CONSISTENT" in verdicts else "NOT COMPARABLE" if "NOT COMPARABLE" in verdicts
               else "INSUFFICIENT DATA")
    return {"against_session": base["session_id"], "k": K, "overall": overall, "features": rows,
            "note": "Compared with this motor's own baseline only. 'CHANGED' means measurably different; it is not "
                    "a fault diagnosis. Baseline repeatability is same-day only until 3 comparable sessions exist."}
