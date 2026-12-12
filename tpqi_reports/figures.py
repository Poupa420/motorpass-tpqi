"""Justified engineering figures (plan §6). Each returns a Fig record: question, limitation, class.

Rejected graphs are not implemented on purpose (efficiency, energy cost, loss-floor bars, TPQI v1 score,
coast-down ranking, phone SPL, correlation maps across 3 motors, mm/s velocity, bearing frequencies at 99 Hz).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import matplotlib
import matplotlib.dates

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from app.brand import HEX, MPL_STYLE  # noqa: E402

from . import analysis as A  # noqa: E402

plt.rcParams.update(MPL_STYLE)
MCOL = {A.MOTORS[0]: HEX["anthracite"], A.MOTORS[1]: "#2E7DB5", A.MOTORS[2]: "#D98C00"}


@dataclass
class Fig:
    id: str
    path: Path
    title: str
    question: str
    limitation: str
    klass: str   # ESSENTIAL | USEFUL | USEFUL (EXPLORATORY)


def _save(fig, out: Path, name: str) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    p = out / f"{name}.png"
    fig.savefig(p)
    plt.close(fig)
    return p


def label(m: str) -> str:
    n = A.nameplate(m)
    return f"{m} · {n.get('manufacturer', '?')} {n.get('p_rated_kw', '?')} kW"


def quality_timeline(out: Path, day: str = A.DAY) -> Fig:
    q = A.quality_timeline(day)
    fig, ax = plt.subplots(figsize=(7.2, 2.6))
    t = q.index
    idle = (q[["pzem", "temperature", "vibration"]].sum(axis=1) == 0)   # logger not recording: not a fault
    for i, c in enumerate(("pzem", "temperature", "vibration")):
        ax.scatter(t[idle], np.full(int(idle.sum()), i), c="#DADCDD", marker="|", s=120, linewidths=1.2)
        ax.scatter(t[~idle], np.full(int((~idle).sum()), i), c=q[c][~idle], cmap="RdYlGn", vmin=0, vmax=1,
                   marker="|", s=120, linewidths=1.2)
    ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%H:%M", tz=t.tz))
    on = q.motor_on.astype(bool)
    ax.fill_between(t, -0.5, 2.5, where=on, color=HEX["signal_yellow"], alpha=0.18, step="mid", label="motor energised")
    ax.set_yticks([0, 1, 2], ["PZEM (V, I, P, PF)", "3 thermocouples", "vibration (not frozen)"])
    ax.set_ylim(-0.6, 2.6)
    ax.grid(False)
    ax.legend(loc="upper left", fontsize=7, frameon=False)
    ax.set_title("Data availability per 10 s bin, 24 Oct 2026\n(green = full nominal rate, red = stream missing while others record, grey = logger idle)",
                 fontsize=8.5)
    return Fig("Q", _save(fig, out, "Q_quality_timeline"), "Data-quality timeline",
               "Which parts of the recorded day are valid, stale, missing or glitched?",
               "Availability is counted against nominal rates (5 Hz PZEM and temperature, 99 Hz vibration); "
               "a frozen MPU repeats the same word and is counted as missing. Idle gaps between tests are expected.",
               "ESSENTIAL")


def vi_steps(out: Path, m: str = A.MOTORS[0]) -> Fig:
    vs = A.variac_steps(m)
    pts = vs["points"]
    V = np.array([p["V"] for p in pts]); current = np.array([p["I"] for p in pts])
    P = np.array([p["P"] for p in pts]); PF = np.array([p["PF"] for p in pts])
    i_n = A.nameplate(m).get("i_rated_a")
    fig, ax = plt.subplots(1, 3, figsize=(7.4, 2.7))
    ax[0].loglog(V, current, "o", c=HEX["anthracite"])
    vv = np.linspace(V.min() * 0.98, V.max() * 1.02, 50)
    ax[0].loglog(vv, current[-1] * (vv / V[-1]) ** vs["exponent_n"], "-", c="#2E7DB5", lw=1,
                 label=f"I ∝ V^{vs['exponent_n']:.1f} ± {vs['exponent_u']:.1f}")
    if i_n:
        ax[0].axhline(i_n, c=HEX["signal_red"], ls="--", lw=1, label=f"nameplate I_N = {i_n:g} A")
    from matplotlib.ticker import NullFormatter, ScalarFormatter
    for axis, ticks in ((ax[0].xaxis, [180, 200, 220, 240]), (ax[0].yaxis, [3, 4, 6, 8, 10])):
        axis.set_major_formatter(ScalarFormatter()); axis.set_minor_formatter(NullFormatter()); axis.set_ticks(ticks)
    ax[0].set_xlabel("V (V)"); ax[0].set_ylabel("I (A)"); ax[0].legend(fontsize=6.5); ax[0].set_title("a  V–I (log–log)")
    ax[1].plot(V, P, "o-", c=HEX["anthracite"]); ax[1].set_xlabel("V (V)"); ax[1].set_ylabel("P_in (W)")
    ax[1].set_title("b  V–P_in")
    ax[2].plot(V, PF, "o-", c=HEX["anthracite"]); ax[2].set_xlabel("V (V)"); ax[2].set_ylabel("PF (1)")
    ax[2].set_title("c  V–PF")
    fig.suptitle(f"{label(m)}: variac steps, uncoupled", fontsize=9.5)
    fig.tight_layout()
    return Fig("1", _save(fig, out, f"F1_vi_steps_{m[-1]}"), f"Voltage steps ({m})",
               "Is the no-load current linear or saturating, and how close is it to nameplate current?",
               f"{len(pts)} points, all above 0.7·V_rated (saturated region only); u is the fit standard error "
               "(k = 1). P_in is total no-load input (all loss when uncoupled); the friction/windage intercept "
               "is NOT RESOLVED from these points and is not shown.",
               "ESSENTIAL")


def run_to_run(out: Path, motors=A.MOTORS) -> Fig:
    st = A.runs(A.day_of(motors[0]))
    fig, ax = plt.subplots(3, 1, figsize=(7.2, 5.2), sharex=False)
    for m in motors:
        g = st[(st.motor == m) & (st.kind == "steady")].reset_index(drop=True)
        x = np.arange(len(g)) + 1
        for k, (c, u) in enumerate((("P", "W"), ("I", "A"), ("PF", "1"))):
            ax[k].errorbar(x, g[c], yerr=g[f"{c}_sd"], fmt="o", ms=3.5, c=MCOL[m], capsize=2, label=label(m))
            ax[k].set_ylabel(f"{c} ({u})")
    ax[0].legend(fontsize=6.5, ncol=1, frameon=False)
    ax[2].set_xlabel("steady run number, in recorded order (same day)")
    ax[0].set_title("Electrical values per steady run: median ± robust SD of 5 Hz frames (first 3 s skipped)")
    fig.tight_layout()
    return Fig("4", _save(fig, out, "F4_run_to_run" + ("" if len(motors) > 1 else "_" + motors[0][-1])),
               "Run-to-run electrical behaviour",
               "Are input power, current and power factor stable from one run to the next?",
               "Same day, same bench only: no day-to-day repeatability exists yet. Motor #1's first five runs "
               "were at 235.6 V (higher mains), so they sit above the rest; that is a voltage effect, not drift.",
               "ESSENTIAL")


def repeatability(out: Path) -> Fig:
    st = A.runs(A.DAY)
    rep = A.repeatability()
    fig, ax = plt.subplots(figsize=(6.4, 2.6))
    for i, m in enumerate(A.MOTORS):
        r = rep[rep.motor == m].iloc[0]
        g = st[(st.motor == m) & (st.kind == "steady") & ((st.V - r.V_ref).abs() <= A.SAME_V_TOL)]
        y = g.P / r.kW
        ax.plot(y, np.full(len(y), i) + np.random.default_rng(1).uniform(-0.12, 0.12, len(y)), "o", ms=4,
                c=MCOL[m], alpha=0.8)
        ax.text(y.max() + 4, i, f"n={len(y)}, SD {r.within_sd:.1f} W/kW", va="center", fontsize=7)
    ax.set_yticks(range(3), [label(m) for m in A.MOTORS])
    ax.set_xlabel("uncoupled P_in per rated kW (W/kW)")
    ax.set_title("Within-motor spread vs between-motor differences")
    ax.margins(x=0.25)
    return Fig("5", _save(fig, out, "F5_repeatability"), "Repeatability vs between-motor variation",
               "Is measurement noise small compared with the differences between motors?",
               "Between-motor differences are NOT quality differences: the motors differ in rating, design and "
               "capacitor. Runs at a different mains voltage (> 3 V away) are excluded from each motor's set.",
               "ESSENTIAL")


def vib_envelope(out: Path, motors=A.MOTORS) -> Fig:
    fig, ax = plt.subplots(figsize=(7.2, 2.6))
    for m in motors:
        v = A.vib_run(m)
        ax.plot(v["env_t_s"], v["env_mg"], c=MCOL[m], lw=1, label=f"{label(m)}  median {v['rms_mg']:.0f} mg")
    ax.set_xlabel("time in the 240 s run (s)"); ax.set_ylabel("1-s RMS acceleration (mg)")
    ax.set_yscale("log"); ax.legend(fontsize=6.5, frameon=False)
    ax.set_title("Vibration envelope (acceleration, not velocity), bolted, same pad")
    return Fig("6", _save(fig, out, "F6_vib_envelope" + ("" if len(motors) > 1 else "_" + motors[0][-1])),
               "Vibration time behaviour", "Is the vibration steady through the run, with no sensor dropouts?",
               "Raw waveform at ~99 Hz sampling is aliased, so only the 1-s RMS envelope is shown. Level depends on "
               "mounting and pad position; motor #3 sat on a three-legged frame (expert note).", "USEFUL")


def vib_spectrum(out: Path, motors=A.MOTORS) -> Fig:
    fig, ax = plt.subplots(len(motors), 1, figsize=(7.2, 1.9 * len(motors) + 0.4), squeeze=False)
    for i, m in enumerate(motors):
        v = A.vib_run(m)
        a = ax[i, 0]
        a.semilogy(v["f_hz"], v["psd"], c=MCOL[m], lw=0.9)
        a.axvspan(max(v["em_folded_hz"] - 1.0, 0.2), v["em_folded_hz"] + 1.6, color=HEX["signal_yellow"], alpha=0.25)
        a.text(v["em_folded_hz"] + 2, a.get_ylim()[1] * 0.3, f"100 Hz magnetic force folded to {v['em_folded_hz']:.2f} Hz: "
               f"{100 * v['em_share']:.0f} % of power", fontsize=7)
        a.set_ylabel("PSD (g²/Hz)"); a.set_title(f"{label(m)}  (fs = {v['fs_hz']:.2f} Hz, Nyquist {v['fs_hz'] / 2:.1f} Hz)",
                                                  fontsize=8.5, loc="left")
    ax[-1, 0].set_xlabel("apparent frequency (Hz)")
    fig.tight_layout()
    return Fig("7", _save(fig, out, "F7_vib_spectrum" + ("" if len(motors) > 1 else "_" + motors[0][-1])),
               "Vibration spectrum with folding",
               "How much of the vibration is magnetic (100 Hz) and how much is mechanical?",
               "Sampling at ~99 Hz folds every component above 49.5 Hz; frequencies are apparent, not true. "
               "fs uncertainty about ±0.1 %; the MPU's 44 Hz low-pass attenuates the folded lines. "
               "No bearing-defect frequencies can be resolved.", "USEFUL")


def temperatures(out: Path, motors=A.MOTORS) -> Fig:
    fig, ax = plt.subplots(1, len(motors), figsize=(7.4, 2.5), sharey=True, squeeze=False)
    for i, m in enumerate(motors):
        t = A.temps_run(m)
        for c, ls in (("T_fan", ":"), ("T_shaft", "--"), ("T_cable", "-")):
            ax[0, i].plot(t["t_s"], t["T"][c], ls, c=MCOL[m], lw=1.1, label=c)
        ax[0, i].set_title(label(m), fontsize=8); ax[0, i].set_xlabel("time (s)")
    ax[0, 0].set_ylabel("housing temperature (°C)"); ax[0, 0].legend(fontsize=6.5, frameon=False)
    fig.tight_layout()
    return Fig("9", _save(fig, out, "F9_temperatures" + ("" if len(motors) > 1 else "_" + motors[0][-1])),
               "Housing temperature during the 240 s run",
               "Did any probe heat abnormally fast, and did the run start warm?",
               "Probes are on the housing, not the winding. The run is far shorter than the thermal time constant, "
               "so no steady state and no temperature-rise class check is possible.", "USEFUL")


def all_fleet(out: Path) -> list[Fig]:
    return [quality_timeline(out), vi_steps(out), run_to_run(out), repeatability(out),
            vib_envelope(out), vib_spectrum(out), temperatures(out)]


def for_motor(m: str, out: Path) -> list[Fig]:
    figs = [run_to_run(out, (m,)), vib_envelope(out, (m,)), vib_spectrum(out, (m,)), temperatures(out, (m,))]
    if "exponent_n" in A.variac_steps(m):
        figs.insert(0, vi_steps(out, m))
    return figs
