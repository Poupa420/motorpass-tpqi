"""D-229: figures + results table for the final report, from the recorded data only.

    MPLBACKEND=Agg "$PY" -m scripts.final_figures OUT_DIR [TPQI_Data root]

Reads the three motor folders (2026-10-24) and the app's derived files; writes
PNG figures and results_summary.csv into OUT_DIR. Nothing is estimated here: a
value that was not measured is written as an empty cell (R3).
"""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

DPI = 150
PROBES = (("T_fan", "fan end"), ("T_shaft", "shaft / bearing end"), ("T_cable", "winding lead exit"))


def _j(p: Path) -> dict:
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def _rows(p: Path) -> list[dict]:
    try:
        return list(csv.DictReader(p.open()))
    except OSError:
        return []


def _f(x) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return math.nan
    return v


def _segments(rows: list[dict]) -> list[list[dict]]:
    """Split a raw CSV into runs where t_s resets (an aborted run and its re-run are both kept, R7)."""
    segs: list[list[dict]] = []
    last = math.inf
    for r in rows:
        t = _f(r.get("t_s"))
        if not segs or t < last:
            segs.append([])
        segs[-1].append(r); last = t
    return segs


def fig_temperatures(motors: list[Path], out: Path) -> str:
    fig, axs = plt.subplots(1, len(motors), figsize=(4.2 * len(motors), 3.4), sharey=True)
    for ax, m in zip(axs, motors):
        segs = _segments(_rows(m / "raw_operational.csv"))
        for k, rows in enumerate(segs):
            t = [_f(r["t_s"]) / 60 for r in rows]
            for c, (key, lab) in enumerate(PROBES):
                y = [_f(r[key]) for r in rows]
                # plausibility screen (D-209 replay: a 2-frame 481 °C MAX6675 glitch on #1)
                y = [v if -20 < v < 200 else math.nan for v in y]
                last = k == len(segs) - 1
                ax.plot(t, y, lw=1.2 if last else .8, color=f"C{c}", ls="-" if last else "--",
                        label=lab if last else None)
        note = f" ({len(segs) - 1} earlier aborted run dashed)" if len(segs) > 1 else ""
        ax.set_title(m.name + note, fontsize=9); ax.set_xlabel("time in uncoupled run (min)"); ax.grid(alpha=.3)
    axs[0].set_ylabel("housing temperature (°C)"); axs[0].legend(fontsize=7)
    fig.suptitle("Fig. 1 — Housing temperatures during the 4-min uncoupled run (raw, 5 Hz)", fontsize=10)
    fig.tight_layout(); fig.savefig(out / "fig1_temperatures.png", dpi=DPI); plt.close(fig)
    return "fig1_temperatures.png"


def fig_power(motors: list[Path], out: Path) -> str:
    fig, ax = plt.subplots(figsize=(8, 3.6))
    for m in motors:
        for name, ls in (("raw_noload.csv", "-"), ("raw_operational.csv", ":")):
            segs = _segments(_rows(m / name))
            for k, seg in enumerate(segs):
                rows = [r for r in seg if _f(r.get("I")) > 0.3]
                if rows:
                    ax.plot([_f(r["t_s"]) for r in rows], [_f(r["P"]) for r in rows], ls, lw=1,
                            color=f"C{int(m.name[-1]) - 1}",
                            label=(f"{m.name} {'no-load' if 'noload' in name else 'operational'}"
                                   + (f" (run {k + 1})" if len(segs) > 1 else "")))
    ax.set_xlabel("time since switch-on (s)"); ax.set_ylabel("input power P (W, calibrated PZEM)")
    ax.set_xscale("log"); ax.grid(alpha=.3); ax.legend(fontsize=6, ncol=2)
    ax.text(0.99, 0.02, "first ~2 s: PZEM frames still carry the pre-start value (excluded from every result)",
            transform=ax.transAxes, ha="right", fontsize=6.5, color="#555")
    ax.set_title("Fig. 2 — Uncoupled input power = total loss (shaft output is zero)", fontsize=10)
    fig.tight_layout(); fig.savefig(out / "fig2_input_power.png", dpi=DPI); plt.close(fig)
    return "fig2_input_power.png"


def fig_subd(motors: list[Path], out: Path) -> str:
    names = [m.name for m in motors]
    vib = [_j(m / "installation_test.json").get("vib_ratio") for m in motors]
    snd = [_j(m / "installation_test.json").get("sound_ratio") for m in motors]
    fig, ax = plt.subplots(figsize=(6.5, 3.4))
    x = range(len(names))
    ax.bar([i - .18 for i in x], [v or 0 for v in vib], .36, label="vibration RMS ratio (MPU6050)")
    ax.bar([i + .18 for i in x], [v or 0 for v in snd], .36, label="sound ratio (phone SPL app)")
    ax.axhline(1, color="k", lw=.8); ax.set_xticks(list(x), names)
    ax.set_ylabel("finger-tight / bolted"); ax.legend(fontsize=7); ax.grid(axis="y", alpha=.3)
    ax.set_title("Fig. 3 — Installation sensitivity (Sub-Study D): >1 = worse when loosely mounted", fontsize=9)
    fig.tight_layout(); fig.savefig(out / "fig3_installation_ratio.png", dpi=DPI); plt.close(fig)
    return "fig3_installation_ratio.png"


def results_table(motors: list[Path], out: Path) -> str:
    cols = ["motor", "make", "p_rated_kw", "i_rated_a", "insulation_class", "topology", "expert_grade",
            "r_cold_ohm", "r_cold_temp_c", "ir_1min_mohm", "ir_3min_mohm", "run_cap_nameplate_uf",
            "run_cap_measured_uf", "noload_p_in_w", "noload_i_a", "noload_v_v", "rotational_best_w",
            "strict_lower_bound_w", "bound_w_per_kw", "meter_phase_sensitivity_w_per_deg",
            "rated_cu_estimate_w_not_in_bound", "u_p_cfw_w", "subd_vib_ratio", "subd_sound_ratio",
            "coastdown_median_s", "coastdown_valid_events", "tpqi_v1_legacy", "tpqi_v1_band", "tpqi_v2_verdict"]
    with (out / "results_summary.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols); w.writeheader()
        for m in motors:
            npl, rr, pi = _j(m / "nameplate.json"), _j(m / "raw_resistance.json"), _j(m / "pi_test.json")
            ins = (_j(m / "inspection.json").get("answers") or {})
            lb = _j(m / "loss_budget.json"); b = lb.get("budget") or {}
            v1, v2 = _j(m / "tpqi.json"), _j(m / "tpqi_v2.json")
            it, cd = _j(m / "installation_test.json"), _j(m / "coastdown.json")
            temps = [v for k, v in (rr.get("temps_at_entry_c") or {}).items() if k != "TAMB" and v is not None]
            nl = _j(m / "noload_loss.json")
            w.writerow({
                "motor": m.name, "make": npl.get("manufacturer"), "p_rated_kw": npl.get("p_rated_kw"),
                "i_rated_a": npl.get("i_rated_a"), "insulation_class": npl.get("insulation_class"),
                "topology": ins.get("topology"), "expert_grade": _j(m / "expert_grade.json").get("grade"),
                "r_cold_ohm": rr.get("R_meas_ohm"),
                "r_cold_temp_c": round(sorted(temps)[len(temps) // 2], 2) if temps else "",
                "ir_1min_mohm": pi.get("r_1min_mohm"), "ir_3min_mohm": pi.get("r_3min_mohm") or pi.get("r_10min_mohm"),
                "run_cap_nameplate_uf": npl.get("run_cap_uf_nameplate"), "run_cap_measured_uf": npl.get("run_cap_uf_measured"),
                "noload_p_in_w": nl.get("input_power_w"), "noload_i_a": round(nl["i_a"], 3) if nl.get("i_a") else "",
                "noload_v_v": nl.get("v_v"), "rotational_best_w": b.get("rotational_best_w"),
                "strict_lower_bound_w": b.get("lower_bound_w"), "bound_w_per_kw": b.get("lower_bound_w_per_kw"),
                "meter_phase_sensitivity_w_per_deg": b.get("sensitivity_w_per_deg"),
                "rated_cu_estimate_w_not_in_bound": b.get("p_cu1_estimate_w"),
                "u_p_cfw_w": (v2.get("measured") or {}).get("u_p_cfw_w"),
                "subd_vib_ratio": it.get("vib_ratio"), "subd_sound_ratio": it.get("sound_ratio"),
                "coastdown_median_s": cd.get("coast_s_median"), "coastdown_valid_events": cd.get("n_valid"),
                "tpqi_v1_legacy": v1.get("tpqi"), "tpqi_v1_band": v1.get("band"), "tpqi_v2_verdict": v2.get("verdict")})
    return "results_summary.csv"


def main(argv: list[str]) -> int:
    out = Path(argv[0]); out.mkdir(parents=True, exist_ok=True)
    root = Path(argv[1]) if len(argv) > 1 else Path.home() / "Desktop/TPQI_Data"
    motors = sorted(p for p in (root / "data").glob("*/") if (p / "nameplate.json").exists())
    for f in (fig_temperatures(motors, out), fig_power(motors, out), fig_subd(motors, out), results_table(motors, out)):
        print(out / f)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
