"""PART P — per-motor equation-summary page.

Renders every equation in the register with the *specific numbers* plugged
in for a given motor. The register (`app/equation_register.py`) knows the
equations, their citations, and their classifications; this module reads
the motor folder's JSONs + raw CSVs and emits an
`equation_summary.md` next to them.

Nothing is assumed — inputs are read from disk. If a value is not on
disk, the row emits `—` for the numeric column and a `missing input:`
note rather than a fabricated placeholder (R3).

The output preserves the SOURCE classification (VERIFIED /
SECONDARY_SOURCE_ONLY / UNSOURCED) next to each equation so the reader
sees the confidence level per row.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from .config import KKTC_TZ
from .equation_register import Verification, verify_all
from .historical_replay import (
    _read_i_from_noload_csv,
    _read_json,
    _read_pf_from_coldstart_csv,
    _read_r_from_resistance_json,
)
from .pi_test import compute_pi
from .pump_condition import BAR_TO_M_WATER
from .tpqi import (
    compute_tpqi,
    r_correct_to_ref_temp,
)


# ─────────────────────────────────────────────────────────────────────────────
# Motor-input loader
# ─────────────────────────────────────────────────────────────────────────────
def _load_motor_inputs(motor_dir: Path) -> dict:
    """Assemble the inputs each equation may need from the motor folder.
    Missing files are silently omitted; each equation caller checks for
    `None` before computing."""
    nameplate = _read_json(motor_dir / "nameplate.json") or {}
    summary   = _read_json(motor_dir / "summary.json")   or {}
    tpqi_snap = summary.get("tpqi") or _read_json(motor_dir / "tpqi.json") or {}
    pi_snap   = _read_json(motor_dir / "pi_test.json") or {}
    pump_snap = _read_json(motor_dir / "pump_condition.json") or {}
    return {
        "r_meas": _read_r_from_resistance_json(motor_dir / "raw_resistance.json"),
        "t_r_meas_c": ((_read_json(motor_dir / "raw_resistance.json") or {})
                       .get("temps_at_entry_c") or {}).get("T_shaft"),
        "r_nominal": nameplate.get("r_nominal_ohm"),
        "i_nl":  _read_i_from_noload_csv(motor_dir / "raw_noload.csv"),
        "i_fl":  nameplate.get("i_rated_a"),
        "pf":    _read_pf_from_coldstart_csv(motor_dir / "raw_coldstart.csv"),
        "v":     nameplate.get("v_rated_v"),
        "wire_diameter_mm": nameplate.get("wire_gauge_mm"),
        "p_rated_kw": nameplate.get("p_rated_kw"),
        "insulation_class": nameplate.get("insulation_class"),
        "r_1min_mohm":  pi_snap.get("r_1min_mohm"),
        "r_10min_mohm": pi_snap.get("r_10min_mohm"),
        "megger": pi_snap if pi_snap.get("method") == "ir_1min_3min" else None,   # D-177
        "pressure_closed_bar": (pump_snap.get("inputs") or {}).get("pressure_closed_bar"),
        "current_closed_a":    (pump_snap.get("inputs") or {}).get("current_closed_a"),
        "shutoff_head_m":       pump_snap.get("shutoff_head_m"),
        "tpqi_inputs":         tpqi_snap.get("inputs") or {},
    }


# ─────────────────────────────────────────────────────────────────────────────
# Per-equation evaluators — best-effort. Each returns (lhs_repr, rhs_repr,
# note) or ("—", "—", "missing input: …") if inputs are absent.
# ─────────────────────────────────────────────────────────────────────────────
def _eval(inputs: dict, eq_id: str) -> tuple[str, str, str]:
    def _need(*keys: str) -> Optional[str]:
        for k in keys:
            if inputs.get(k) is None:
                return k
        return None

    if eq_id == "EQ-01":
        miss = _need("r_meas", "t_r_meas_c")
        if miss: return "—", "—", f"missing input: {miss}"
        # D-154: the measurement temperature is the recorded housing probe at
        # entry (cold motor ≈ winding); it was a hard-coded 25 °C.
        t_m = float(inputs["t_r_meas_c"])
        val = r_correct_to_ref_temp(float(inputs["r_meas"]), t_m, 20.0)
        return (f"R@{t_m:.1f} → R@20 = {val:.3f} Ω (T = housing probe at R entry)",
                "IEEE 114 §5.1.5.1.1 Eq (3)", "primary text on disk")
    if eq_id == "EQ-02":
        # D-154: needs the turn count and mean turn length, which are not
        # recorded per motor; the old row evaluated it with an invented
        # 300 turns × 0.3 m and showed the result as this motor's R.
        return ("— (not evaluated: turn count / mean turn length not recorded)",
                "= 4·ρ·L/(π·d²)", "textbook (Griffiths §7.1.2)")
    if eq_id in ("EQ-03", "EQ-04"):
        inp = inputs["tpqi_inputs"]
        if not inp:
            return "—", "—", "missing input: TPQI inputs on disk"
        pf = inp.get("PF_steady_state", inp.get("PF_coldstart"))
        if pf is None:                     # D-153: was a 0.22 stand-in (R3)
            return "—", "—", "missing input: cold-start PF"
        tr = compute_tpqi(
            float(inp["R_meas_ohm"]), float(inp["R_nominal_ohm"]),
            float(inp["I_NL_A"]), float(inp["I_FL_A"]), float(pf),
        )
        if eq_id == "EQ-03":
            return (f"S_Ra={tr.s_ra}, S_Ic={tr.s_ic}, S_PF={tr.s_pf}",
                    "triangular kernel (UNSOURCED)", "project-internal")
        return (f"TPQI = {tr.tpqi} → {tr.band}", "0.40·S_Ra + 0.30·S_Ic + 0.30·S_PF", "project-internal")
    if eq_id == "EQ-05":
        m = inputs.get("megger")
        if m:                              # D-177: 1/3-min intact check, no PI ratio
            return (f"PI not taken (D-177) — megger {m.get('band')}",
                    m.get("verdict", ""), "IEEE 43-2013 Table 3 minimum (SECONDARY)")
        miss = _need("r_1min_mohm", "r_10min_mohm", "p_rated_kw")
        if miss: return "—", "—", f"missing input: {miss}"
        p = compute_pi(float(inputs["r_1min_mohm"]),
                       float(inputs["r_10min_mohm"]),
                       p_rated_kw=float(inputs["p_rated_kw"]))
        return f"PI = {p.pi}", f"→ {p.band}", "IEEE 43-2013 (SECONDARY per D-92)"
    if eq_id == "EQ-06":
        return ("—", "P = ρ·g·H·Q  (needs flow measurement)",
                "textbook; not evaluated — no flow meter (D-95)")
    if eq_id == "EQ-07":
        return (f"1 bar → {BAR_TO_M_WATER} m of water head",
                "BIPM + CGPM", "public sources")
    if eq_id == "EQ-08":
        return ("— (GUM propagator; see uncertainty block)",
                "u²(f) = Σᵢ (∂f/∂xᵢ)² · u²(xᵢ)",
                "JCGM 100:2008 (public)")
    if eq_id == "EQ-09":
        return ("R_hot = R_cold · (T_hot + 234.5)/(T_cold + 234.5)",
                "reuses EQ-01 formula", "IEEE 114 primary on disk")
    if eq_id == "EQ-10":
        inp = inputs["tpqi_inputs"]
        if not inp or inputs.get("r_meas") is None:
            return "—", "—", "missing input: tpqi.inputs.I_NL_A + R_meas"
        i = float(inp["I_NL_A"]); r = float(inputs["r_meas"])
        return f"P_cu(I_NL) = {i*i*r:.2f} W", "I²·R", "Joule (textbook)"
    if eq_id == "EQ-11":
        inp = inputs["tpqi_inputs"]
        if not inp or inputs.get("v") is None:
            return "—", "—", "missing input: V + I_NL"
        v = float(inputs["v"]); i = float(inp["I_NL_A"])
        s = v * i
        return f"S = V·I = {s:.1f} VA", "IEEE 1459-2010 §3 (SEC)", "identity is textbook"
    if eq_id == "EQ-12":
        return ("— (P_loss = P_cu + P_const; run PART H sweep for P_fw)",
                "IEEE 114 §7.4 primary on disk", "definition")
    if eq_id == "EQ-13":
        # Value only available if installation_test.json present — skip.
        return ("—", "vib_unanchored/vib_anchored  (Sub-Study D)",
                "ISO 20816-1 §5.3 (SECONDARY per D-93)")
    if eq_id == "EQ-14":
        return ("— (cycling drift %; needs cycling_test.json)",
                "peak-to-peak drift metric (UNSOURCED)", "project-internal")
    if eq_id == "EQ-15":
        return ("— (Hann-windowed real FFT)", "textbook", "Oppenheim & Schafer §8.1")
    if eq_id == "EQ-16":
        return ("— (bearing kinematic identities; N/A on this rig per D-84)",
                "textbook", "Randall 2011 ch 5.2")
    if eq_id == "EQ-17":
        # D-154: was evaluated at an illustrative T_h = 80 °C, I = 6.3 A and
        # shown as this motor's winding temperature. Not evaluated here; the
        # real call site uses the operational run's own I and T.
        return ("— (not evaluated on this page: needs the operational I and T_housing)",
                "T_h + I²·R·R_th", "IEC 60034-1 Class F (SEC per D-92)")
    if eq_id == "EQ-18":
        return ("—", "Σ log(P(x|H))", "Duda/Hart textbook")
    if eq_id == "EQ-19":
        return ("—", "T(t) = T_amb + ΔT∞·(1−e^{-t/τ})", "textbook Bergman ch 5.3")
    if eq_id == "EQ-20":
        return ("— (needs τ, ΔT∞ from fit)", "P = m·c·ΔT∞/τ", "textbook")
    if eq_id == "EQ-21":
        return ("— (per-run θ_mech / θ_elec / θ_rotor triple)",
                "sum-to-zero identity", "project-internal (UNSOURCED)")
    if eq_id == "EQ-22":
        return ("—", "CEI = (T_fan−T_amb) / (mean(T_cable,T_shaft)−T_amb)",
                "project-internal (UNSOURCED)")
    if eq_id == "EQ-23":
        return ("— (no-load V² sweep; needs multi-voltage capture)",
                "OLS: (P_in − I²R) vs V²", "IEEE 114 §7.3.3 primary on disk")
    if eq_id == "EQ-24":
        return ("— (three-way loss decomposition; needs PART H sweep)",
                "P_residual = P_in − P_stator − P_fw",
                "Veinott ch5-6 (SEC per D-92)")
    if eq_id in ("EQ-25", "EQ-26", "EQ-27", "EQ-28"):
        return ("— (broadband/crest/kurtosis/velocity; needs vibration_metrics.json)",
                "textbook", "Randall/DeCarlo/numpy")
    if eq_id == "EQ-29":
        return ("— (Kendall τ-b; needs ≥4 paired fleet scores)",
                "scipy.stats.kendalltau", "Kendall Biometrika 1938 public")
    if eq_id == "EQ-30":
        miss = _need("pressure_closed_bar")
        if miss:
            return "—", "H = 10.197·P_bar", "ANSI/HI 1.3 §1.3 (SECONDARY per D-92)"
        p_bar = float(inputs["pressure_closed_bar"])
        return (f"H_shutoff = {p_bar} × {BAR_TO_M_WATER} = {p_bar*BAR_TO_M_WATER:.2f} m",
                "H = P/(ρ·g)", "BIPM/CGPM base identity")
    if eq_id == "EQ-31":
        return ("— (curve_fit pcov 95 % CI; used by PART D4 / H2)",
                "1.96·√diag(pcov)", "scipy public docs")
    return ("—", "—", "no evaluator for this EQ id")


# ─────────────────────────────────────────────────────────────────────────────
# Rendering
# ─────────────────────────────────────────────────────────────────────────────
def render(motor_dir: str | Path,
             verifs: Optional[list[Verification]] = None) -> str:
    motor_dir = Path(motor_dir)
    if verifs is None:
        verifs = verify_all()

    inputs = _load_motor_inputs(motor_dir)

    lines: list[str] = []
    lines.append(f"# Equation summary — {motor_dir.name}")
    lines.append("")
    lines.append(f"_Generated: {datetime.now(KKTC_TZ).isoformat(timespec='seconds')}_")
    lines.append("")
    lines.append("Every equation registered in `app/equation_register.py`,")
    lines.append("with this motor's specific inputs plugged in.")
    lines.append("Source classification per row: VERIFIED / SECONDARY_SOURCE_ONLY / UNSOURCED.")
    lines.append("Missing inputs emit `—` — nothing fabricated (R3).")
    lines.append("")
    lines.append("| ID | Source | Domain | Name | Value / expression | Note |")
    lines.append("|---|---|---|---|---|---|")
    for v in verifs:
        lhs, rhs, note = _eval(inputs, v.id)
        # Combine lhs + rhs in one column separated by ' | '
        expr = f"{lhs} · {rhs}" if lhs != "—" else rhs
        lines.append(f"| {v.id} | {v.source_level} | {v.domain} | "
                     f"{v.name} | {expr} | {note} |")
    lines.append("")
    lines.append("_source citations: see `app/equation_register.py` / "
                 "`project_context/EQUATION_REGISTER.md`._")
    return "\n".join(lines) + "\n"


def write_equation_summary_md(motor_dir: str | Path) -> Path:
    motor_dir = Path(motor_dir)
    text = render(motor_dir)
    out = motor_dir / "equation_summary.md"
    out.write_text(text, encoding="utf-8")
    return out


if __name__ == "__main__":
    import sys as _sys
    from pathlib import Path as _P
    m1 = _P(_sys.argv[1]) if len(_sys.argv) > 1 else _P.home() / "Desktop/TPQI_Data/archive/pre_2026-10-24/24072026#1"
    if m1.exists():
        p = write_equation_summary_md(m1)
        print(f"Wrote {p}  ({p.stat().st_size} bytes)")
