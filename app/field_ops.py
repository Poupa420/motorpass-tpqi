"""D-225 — shop-day operations as plain functions (one owner, R6).

The app's dialogs (app/ui/field_dialogs.py) and the thin scripts both call these,
so the operator never needs a command line on shop day. Every write creates a new
file or keeps the previous one (R7); every refusal is a plain-words reason (R8).
"""
from __future__ import annotations

import json
import math
import shutil
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Optional

from .config import KKTC_TZ

PURPOSES = {
    "retest": "a RETEST of the same motor (second day, nothing repaired)",
    "after_rewind": "the AFTER-REWIND test of a motor tested BEFORE repair",
    "twin": "a NEW SAME-MODEL motor (twin reference) for a rewound motor",
    "seeded_fault": "a SEEDED-FAULT run (wire in series) of a motor",
}
CAP_I_TOL_FRAC = 0.15       # UNSOURCED (D-225): measured vs expected capacitor current; worse → redo


def _stamp() -> str:
    return datetime.now(KKTC_TZ).strftime("%Y%m%d_%H%M%S")


def _now() -> str:
    return datetime.now(KKTC_TZ).isoformat(timespec="seconds")


def motors(root: Path) -> list[str]:
    d = Path(root) / "data"
    return sorted(p.name for p in d.glob("*") if p.is_dir()) if d.exists() else []


# ─── link a new motor folder to an earlier one ───────────────────────────────
def link_motor(root: Path, new: str, original: str, purpose: str, note: str = "") -> tuple[bool, str]:
    if purpose not in PURPOSES:
        return False, f"unknown purpose {purpose!r}"
    if new == original:
        return False, "a motor cannot be linked to itself"
    n, o = Path(root) / "data" / new, Path(root) / "data" / original
    if not (n.is_dir() and o.is_dir()):
        return False, "both motor folders must exist"
    p = n / "retest_of.json"
    if p.exists():
        return False, f"{new} is already linked ({json.loads(p.read_text()).get('original')}) — not overwritten"
    p.write_text(json.dumps({"original": original, "purpose": purpose, "note": note, "dated": _now()}, indent=2))
    return True, f"{new} recorded as {PURPOSES[purpose]} {original}"


def links(root: Path) -> list[dict]:
    out = []
    for m in motors(root):
        p = Path(root) / "data" / m / "retest_of.json"
        if p.exists():
            try:
                out.append({"motor": m, **json.loads(p.read_text())})
            except ValueError:
                continue
    return out


# ─── meter phase check (run capacitor alone) ─────────────────────────────────
def phase_check(root: Path, v: float, i: float, p: float, cap_uf: Optional[float],
                note: str = "", save: bool = True) -> dict:
    """Compute |Δφ|max on the spot, say PASS / REDO in plain words, and list which
    motors' bounds stay positive once lowered by Q·|Δφ|max."""
    from .loss_budget import budget_for_folder
    from .meter_check import phase_error_bound, phase_term_w
    r = phase_error_bound(p, v, i)
    redo = []
    if cap_uf:
        i_exp = v * 2 * math.pi * 50.0 * cap_uf * 1e-6
        r["i_expected_a"] = round(i_exp, 3)
        if abs(i - i_exp) > CAP_I_TOL_FRAC * i_exp:
            redo.append(f"current {i:.2f} A is not the {i_exp:.2f} A a {cap_uf:g} µF capacitor should draw — "
                        "wrong capacitor value, a damaged capacitor, or something else is plugged in")
    if i < 0.3:
        redo.append("current below 0.3 A — the reading is too small to judge; use a bigger capacitor (≥ 16 µF)")
    survive = []
    for m in motors(root):
        b = budget_for_folder(Path(root) / "data" / m)
        if b.rotational_strict_w is None or b.anchor_p_in_w is None:
            continue
        lb = json.loads((Path(root) / "data" / m / "loss_budget.json").read_text()) \
            if (Path(root) / "data" / m / "loss_budget.json").exists() else {}
        src = (lb.get("budget") or {})
        v0 = _top_v(root, m)
        if v0 is None:
            continue
        term = phase_term_w(v0[0], v0[1], v0[2], r["dphi_max_rad"])
        corrected = b.rotational_strict_w - term
        survive.append({"motor": m, "bound_before_w": b.rotational_strict_w, "phase_term_w": round(term, 1),
                        "bound_after_w": round(corrected, 1), "survives": corrected > 0,
                        "source": src.get("source", b.source)})
    r.update({"cap_uf": cap_uf, "note": note, "dated": _now(), "redo_reasons": redo,
              "verdict": ("REDO THE READING — " + "; ".join(redo)) if redo else
                         f"PASS — meter phase error ≤ {r['dphi_max_deg']}°",
              "motors": survive})
    if save and not redo:
        out = Path(root) / "calibration" / f"phase_check_{_stamp()}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(r, indent=2))
        r["saved_to"] = str(out)
    return r


def _top_v(root: Path, m: str) -> Optional[tuple[float, float, float]]:
    """(V, I, P) of the point the bound was taken at (sweep top, else the lower run)."""
    from .loss_budget import budget_for_folder
    base = Path(root) / "data" / m
    try:
        sw = json.loads((base / "noload_sweep.json").read_text()).get("separation") or {}
    except (OSError, ValueError):
        sw = {}
    if sw.get("v_top_v") and sw.get("i_top_a") and sw.get("p_in_top_w"):
        return float(sw["v_top_v"]), float(sw["i_top_a"]), float(sw["p_in_top_w"])
    b = budget_for_folder(base)
    name = b.source.rsplit("= ", 1)[-1] if "= " in b.source else ""
    try:
        d = json.loads((base / name).read_text()) if name else {}
    except (OSError, ValueError):
        d = {}
    if d.get("v_v") and d.get("i_a") and d.get("input_power_w"):
        return float(d["v_v"]), float(d["i_a"]), float(d["input_power_w"])
    return None


# ─── before/after and twin comparisons (energy_report adds them automatically) ─
def comparisons(root: Path) -> list[dict]:
    """For every 'after_rewind' or 'twin' link: the change in measured no-load input
    (R-free) and in the strict bound, with u = √(u₁² + u₂²) from the run spread (D-212)."""
    from .loss_budget import budget_for_folder
    from .tpqi_v2 import no_load_loss_with_u
    out: list[dict] = []
    for ln in links(root):
        if ln.get("purpose") not in ("after_rewind", "twin"):
            continue
        if ln["purpose"] == "after_rewind":
            after, before = ln["motor"], ln["original"]
            what = f"rewind changed losses of {before} → {after}"
        else:
            after, before = ln["original"], ln["motor"]          # rewound vs its new twin
            what = f"rewound {after} vs new same-model twin {before}"
        a, b = (budget_for_folder(Path(root) / "data" / x) for x in (after, before))
        if a.anchor_p_in_w is None or b.anchor_p_in_w is None:
            out.append({"what": what, "status": "INSUFFICIENT DATA — both motors need a no-load run"})
            continue
        ua = no_load_loss_with_u(Path(root) / "data" / after)[1] or 0.0
        ub = no_load_loss_with_u(Path(root) / "data" / before)[1] or 0.0
        u = math.hypot(ua, ub)
        d = a.anchor_p_in_w - b.anchor_p_in_w
        line = (f"{what}: no-load input {d:+.0f} W (± {2 * u:.0f} W, 95 %) — "
                + ("a real change" if abs(d) > 2 * u else "not distinguishable from zero"))
        out.append({"what": what, "after": after, "before": before, "delta_p_in_w": round(d, 1),
                    "u_w": round(u, 1), "significant": abs(d) > 2 * u,
                    "delta_strict_bound_w": (round(sa - sb, 1) if (sa := a.rotational_strict_w) is not None
                                             and (sb := b.rotational_strict_w) is not None else None),
                    "line": line,
                    "note": "TPQI v2 gives the formal verdict once the reference is set (Shop day → Set rewind reference)."})
    return out


# ─── rewind reference (TPQI v2) ──────────────────────────────────────────────
def set_reference(root: Path, rewound: str, reference: str, source: str, note: str = "") -> tuple[bool, str]:
    from .config import TPQI_V2_REFERENCE_FILE
    from .tpqi_v2 import REFERENCE_SOURCES, reference_from_folder, tpqi_v2_for_folder
    if source not in REFERENCE_SOURCES or source == "oem_datasheet":
        return False, "choose 'pre_rewind_same_unit' or 'new_same_model_unit'"
    rw, rf = Path(root) / "data" / rewound, Path(root) / "data" / reference
    if rewound == reference or not (rw.is_dir() and rf.is_dir()):
        return False, "pick two different, existing motors"
    ref = reference_from_folder(rf, source, note or f"from {reference}")
    if ref.p_cfw_w is None or ref.r20_ohm is None:
        return False, f"{reference} has no cold R or no no-load loss yet — test it fully first"
    out = rw / TPQI_V2_REFERENCE_FILE
    if out.exists():
        shutil.copy2(out, out.with_name(f"tpqi_reference.pre_{_stamp()}.json"))
    out.write_text(json.dumps(asdict(ref), indent=2))
    v2 = rw / "tpqi_v2.json"
    if v2.exists():
        shutil.copy2(v2, v2.with_name(f"tpqi_v2.pre_{_stamp()}.json"))
    res = tpqi_v2_for_folder(rw)
    v2.write_text(json.dumps(res.as_dict(), indent=2, ensure_ascii=False))
    return True, f"TPQI v2 for {rewound}: {res.verdict} — " + " ".join(res.reasons[-2:])


# ─── seeded fault ────────────────────────────────────────────────────────────
def wire_plan(i_nl_a: float, mains_v: float = 230.0, target_w: float = 20.0) -> dict:
    """ΔR, wire Ø and length for the seeded-fault run (CHECKLIST, D-226)."""
    dr = target_w / (i_nl_a * i_nl_a)
    capped = i_nl_a * dr > 0.05 * mains_v
    if capped:
        dr = 0.05 * mains_v / i_nl_a
    d = math.sqrt(i_nl_a / 7.85)
    d_std = math.ceil(d * 10) / 10                 # next 0.1 mm wire
    length = dr * d_std ** 2 / 0.02195
    return {"delta_r_ohm": round(dr, 2), "wire_d_mm": d_std, "length_m": round(length, 1),
            "signal_w": round(i_nl_a * i_nl_a * dr, 1), "drop_capped": capped,
            "practical": length <= 20.0,
            "advice": ("OK — lay the wire out in loose loops in free air, not on the reel" if length <= 20.0 else
                       "SKIP (optional) — more than 20 m of wire; a wire left on its reel adds inductance "
                       "and traps the heat (D-226)")}


def seeded_fault(root: Path, base: str, seeded: str, delta_r_ohm: float,
                 length_m: Optional[float] = None) -> tuple[bool, dict]:
    from .loss_budget import budget_for_folder, seeded_fault_check
    from .tpqi_v2 import no_load_loss_with_u
    b, s = Path(root) / "data" / base, Path(root) / "data" / seeded
    try:
        a = json.loads((b / "noload_loss.json").read_text())
        c = json.loads((s / "noload_loss.json").read_text())
    except (OSError, ValueError):
        return False, {"verdict": "both motors need a finished no-load run first"}
    out = s / "seeded_fault.json"
    if out.exists():
        return False, {"verdict": f"{seeded} already has a seeded-fault result — not overwritten"}
    _, u0, _, _ = no_load_loss_with_u(b)
    r = seeded_fault_check(p0_w=a["input_power_w"], v0_v=a["v_v"], i0_a=a["i_a"],
                           p1_w=c["input_power_w"], v1_v=c["v_v"], i1_a=c["i_a"], pf1=c.get("pf"),
                           delta_r_ohm=delta_r_ohm, rotational_w=budget_for_folder(b).rotational_best_w,
                           u_run_w=u0 or 0.0)
    r.update({"base": base, "seeded": seeded, "wire_length_m": length_m, "dated": _now()})
    out.write_text(json.dumps(r, indent=2))
    return True, r


# ─── energy inputs (customer hours, shop count, exchange rate) ───────────────
def save_energy_inputs(root: Path, *, hours_per_day: Optional[float], months_per_year: Optional[float],
                       hours_source: str, rewinds_per_year: Optional[int], rewinds_source: str,
                       tl_per_usd: Optional[float], fx_date: str, fx_source: str) -> dict:
    p = Path(root) / "energy_inputs.json"
    old = json.loads(p.read_text()) if p.exists() else {}
    if p.exists():
        shutil.copy2(p, p.with_name(f"energy_inputs.pre_{_stamp()}.json"))
    hours = (round(hours_per_day * 30.4 * months_per_year)
             if hours_per_day and months_per_year else None)
    new = {**old,
           "hours_per_year": hours,
           "hours_source": (f"{hours_per_day:g} h/day × {months_per_year:g} months × 30.4 d — {hours_source}"
                            if hours else "not given — INSUFFICIENT DATA"),
           "shop_rewinds_per_year": rewinds_per_year, "rewinds_source": rewinds_source,
           "tl_per_usd": tl_per_usd, "fx_source": f"{fx_source} ({fx_date})" if tl_per_usd else "",
           "fx_date": fx_date, "dated": _now()}
    p.write_text(json.dumps(new, indent=2, ensure_ascii=False))
    return new
