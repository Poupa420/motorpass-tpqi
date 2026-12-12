"""Intermittent-duty cycling test (deviation D-14).

Runs N ON/OFF cycles and captures the "starting fingerprint" of the motor
each cycle. Compares cycle-to-cycle drift to catch failures that steady-state
runs hide:

    * Starting-capacitor degradation  → starting PF drifts across cycles.
    * Shorted starting-winding turns  → inrush current drifts.
    * Bearing wear                    → inrush drops as bearings warm.

Verdict thresholds are in `config.py`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Iterable, Optional

from .config import (
    CYCLING_DRIFT_BORDERLINE_MAX_PCT,
    CYCLING_DRIFT_CONSISTENT_MAX_PCT,
    KKTC_TZ,
    PZEM_PF_RESOLUTION,
)


# ─────────────────────────────────────────────────────────────────────────────
# Per-cycle capture
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class CycleSample:
    cycle_num: int
    # D-143: None = not measured (R3), never 0.0.
    inrush_i_a: Optional[float]      # NOT measurable with the PZEM (see summarise_cycle)
    starting_pf_5s: Optional[float]  # PF at t≈5 s in this cycle
    steady_i_a: Optional[float]      # avg I over the last CYCLING_STEADY_TAIL_S
    steady_pf: Optional[float]
    on_duration_s: float
    housing_c_start: float
    housing_c_end: float

    def as_dict(self) -> dict:
        return asdict(self)


# ─────────────────────────────────────────────────────────────────────────────
# Aggregated result
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class CyclingResult:
    cycles: list[CycleSample]
    starting_pf_drift_pct: Optional[float]   # D-143: None = fewer than 2 measured cycles
    inrush_drift_pct: Optional[float]
    steady_i_drift_pct: Optional[float]
    max_drift_pct: Optional[float]
    verdict: str
    plain_note: str
    dated: str = ""
    # D-194: PF spread ≤ one PZEM register step — kept above, not used in the verdict.
    starting_pf_within_resolution: Optional[bool] = None

    def __post_init__(self):
        if not self.dated:
            self.dated = datetime.now(KKTC_TZ).isoformat(timespec="seconds")

    def as_dict(self) -> dict:
        return {
            **asdict(self),
            "cycles": [c.as_dict() for c in self.cycles],
        }


def cycling_result_from_dict(d: dict) -> CyclingResult:
    """D-197: rebuild a stored cycling_test.json (resume). Keeps the per-cycle
    samples — the old resume used cycles=[], so every later summary rewrite
    dropped them. Absent / null drifts stay None (D-143, R3)."""
    return CyclingResult(
        cycles=[CycleSample(**c) for c in d.get("cycles") or []],
        starting_pf_drift_pct=d.get("starting_pf_drift_pct"),
        inrush_drift_pct=d.get("inrush_drift_pct"),
        steady_i_drift_pct=d.get("steady_i_drift_pct"),
        max_drift_pct=d.get("max_drift_pct"),
        verdict=d.get("verdict", ""),
        plain_note=d.get("plain_note", ""),
        dated=d.get("dated", ""),
        starting_pf_within_resolution=d.get("starting_pf_within_resolution"),
    )


def _drift_pct(values: Iterable[Optional[float]]) -> Optional[float]:
    """EQ-14. D-143: None when it cannot be computed (< 2 measured values or a
    zero mean) — "no data" is not "0 % drift" (R8)."""
    xs = [v for v in values if v is not None]
    if len(xs) < 2:
        return None
    mean = sum(xs) / len(xs)
    if mean == 0:
        return None
    return 100.0 * (max(xs) - min(xs)) / abs(mean)


def _verdict(max_drift: float) -> tuple[str, str]:
    if max_drift < CYCLING_DRIFT_CONSISTENT_MAX_PCT:
        return "CONSISTENT", (
            "Starting fingerprint is stable across cycles — starting circuit "
            "is healthy.")
    if max_drift < CYCLING_DRIFT_BORDERLINE_MAX_PCT:
        return "BORDERLINE", (
            "Slight drift across cycles. Monitor over service — starting "
            "capacitor may be aging.")
    return "DEGRADED", (
        "Significant drift across cycles. Likely causes: starting capacitor "
        "weak, starting winding shorts, or bearing wear. Recommend inspection.")


def compute_cycling(cycles: list[CycleSample]) -> CyclingResult:
    if not cycles:
        raise ValueError("no cycles supplied")
    pf_d      = _drift_pct(c.starting_pf_5s for c in cycles)
    inrush_d  = _drift_pct(c.inrush_i_a     for c in cycles)
    steady_d  = _drift_pct(c.steady_i_a     for c in cycles)
    # D-194: a PF spread of one register step (0.01) is quantisation, not drift.
    pfs = [c.starting_pf_5s for c in cycles if c.starting_pf_5s is not None]
    pf_res = None if pf_d is None else (max(pfs) - min(pfs)) <= PZEM_PF_RESOLUTION + 1e-9
    measured  = [d for d in (None if pf_res else pf_d, inrush_d, steady_d) if d is not None]
    if pf_res and not measured:
        measured = [0.0]
    max_d     = max(measured) if measured else None
    if max_d is None:
        verdict, note = "INSUFFICIENT_DATA", "Fewer than 2 measured cycles — no drift can be computed."
    else:
        verdict, note = _verdict(max_d)
        if pf_res and pf_d:
            note += (f" (Starting-PF spread {pf_d:.1f} % is one 0.01 PZEM resolution step — "
                     "not counted as drift.)")
    r2 = lambda x: None if x is None else round(x, 2)  # noqa: E731
    return CyclingResult(
        cycles=cycles,
        starting_pf_drift_pct=r2(pf_d),
        inrush_drift_pct=r2(inrush_d),
        steady_i_drift_pct=r2(steady_d),
        max_drift_pct=r2(max_d),
        verdict=verdict,
        plain_note=note,
        starting_pf_within_resolution=pf_res,
    )


# ─────────────────────────────────────────────────────────────────────────────
# D-84 (PART D7) — thermal-trend detection across cycles.
#
# Motor #2 cycling showed housing temperature falling on cycles 1–2 then rising
# on cycle 3, with steady current drifting 9.521 → 9.588 → 9.680 A across three
# cycles. A monotonic rise in BOTH steady current and housing temperature is a
# possible thermal-runaway indicator; from three points it's suggestive, not
# proof — flag it, don't over-claim.
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class CycleTrend:
    n_cycles: int
    steady_i_slope_a_per_cycle: float
    steady_i_slope_stderr: float
    steady_i_p_value: float
    steady_i_r_squared: float
    housing_c_slope_per_cycle: float
    housing_c_slope_stderr: float
    housing_c_p_value: float
    housing_c_r_squared: float
    both_rising: bool                   # both slopes > 0
    thermal_runaway_flag: bool          # both_rising AND both R² > 0.7 AND p < 0.10
    note: str

    def as_dict(self) -> dict:
        return asdict(self)


def detect_cycle_trend(cycles: list[CycleSample]) -> CycleTrend | None:
    """Linear trend test on steady current + housing temperature across cycles.

    Uses scipy.stats.linregress → slope, stderr, p-value, R². Flags monotonic
    rise in BOTH signals as a possible thermal-runaway indicator requiring a
    longer run to confirm. Explicitly does not over-claim from three points."""
    if len(cycles) < 3:
        return None                              # ponytail: no trend from < 3 pts
    from scipy.stats import linregress
    xs = [float(c.cycle_num) for c in cycles]
    i_vals = [c.steady_i_a for c in cycles]
    h_vals = [c.housing_c_end for c in cycles]
    ri = linregress(xs, i_vals)
    rh = linregress(xs, h_vals)
    both_up = (ri.slope > 0 and rh.slope > 0)
    # Both R² > 0.7 rules out random walk; p < 0.10 rules out coincidence
    # (loose because n is tiny; a longer run is the confirmation).
    flag = bool(both_up and (ri.rvalue ** 2 > 0.7) and (rh.rvalue ** 2 > 0.7)
                and ri.pvalue < 0.10 and rh.pvalue < 0.10)
    if flag:
        note = (f"MONOTONIC RISE in both steady current and housing "
                f"temperature across {len(cycles)} cycles. Possible thermal-"
                f"runaway indicator — requires a longer run to confirm. "
                f"I slope={ri.slope:.4f} A/cycle (p={ri.pvalue:.3f}, "
                f"R²={ri.rvalue**2:.2f}); housing slope={rh.slope:.2f} "
                f"°C/cycle (p={rh.pvalue:.3f}, R²={rh.rvalue**2:.2f}).")
    else:
        note = (f"No thermal-runaway pattern detected in {len(cycles)} cycles. "
                f"Current slope {ri.slope:.4f} A/cycle "
                f"(p={ri.pvalue:.3f}), housing slope {rh.slope:.2f} °C/cycle "
                f"(p={rh.pvalue:.3f}).")
    return CycleTrend(
        n_cycles=len(cycles),
        steady_i_slope_a_per_cycle=round(float(ri.slope), 4),
        steady_i_slope_stderr=round(float(ri.stderr), 4),
        steady_i_p_value=round(float(ri.pvalue), 4),
        steady_i_r_squared=round(float(ri.rvalue) ** 2, 3),
        housing_c_slope_per_cycle=round(float(rh.slope), 3),
        housing_c_slope_stderr=round(float(rh.stderr), 3),
        housing_c_p_value=round(float(rh.pvalue), 4),
        housing_c_r_squared=round(float(rh.rvalue) ** 2, 3),
        both_rising=both_up,
        thermal_runaway_flag=flag,
        note=note,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Cycle-runner state used by the GUI (holds intermediate sample buffers)
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class CyclingRunState:
    """Live state for the currently-running cycling test.

    The GUI drives phase transitions with ON / OFF timers; this dataclass just
    accumulates the samples so the analysis is deterministic.
    """
    cycle_idx: int = 0                              # 0..CYCLING_N_CYCLES-1
    phase: str = "idle"                             # "on" | "off" | "idle" | "done"
    phase_started_at: float = 0.0
    on_samples: list[dict] = field(default_factory=list)
    inrush_samples: list[dict] = field(default_factory=list)  # first 200 ms
    completed: list[CycleSample] = field(default_factory=list)

    def start_new_cycle(self, t_now: float, housing_c_start: float) -> None:
        self.cycle_idx += 1
        self.phase = "on"
        self.phase_started_at = t_now
        self.on_samples.clear()
        self.inrush_samples.clear()
        self._housing_start = housing_c_start


def summarise_cycle(cycle_num: int,
                     on_samples: list[dict],
                     inrush_samples: list[dict],
                     on_duration_s: float,
                     housing_c_start: float,
                     housing_c_end: float,
                     start_pf_target_s: float = 5.0,
                     steady_tail_s: float = 3.0) -> CycleSample:
    """Build a CycleSample from the raw samples of one ON phase.

    D-196 definitions: starting_pf_5s = the PF sample nearest
    t = start_pf_target_s after ON; steady_i_a / steady_pf = MEAN (not median)
    of the samples with t ≥ on_duration_s − steady_tail_s (the last 3 s, ~15
    samples at 5 Hz; fallback the last 20 % of samples). EQ-14 drift is then
    (max − min) / mean over the cycles."""
    if not on_samples:
        # D-143: nothing was measured — None, not a synthetic 0.0 (R3).
        return CycleSample(
            cycle_num=cycle_num, inrush_i_a=None, starting_pf_5s=None,
            steady_i_a=None, steady_pf=None, on_duration_s=on_duration_s,
            housing_c_start=housing_c_start, housing_c_end=housing_c_end)

    # D-143: the PZEM refreshes current ~once a second (D-21 round-robin), so a
    # CYCLING_INRUSH_MS (200 ms, Fitzgerald ch 6 §6.7) inrush cannot be
    # resolved: the window only ever holds a held register (0.0 before the
    # first refresh). Inrush is NOT measurable on this rig.
    del inrush_samples
    # PF nearest t=start_pf_target_s
    best = min(on_samples, key=lambda s: abs(s["t"] - start_pf_target_s))
    starting_pf = best["PF"]
    tail = [s for s in on_samples if s["t"] >= on_duration_s - steady_tail_s]
    if not tail:
        tail = on_samples[-max(1, int(len(on_samples) * 0.2)):]
    steady_i = sum(s["I"] for s in tail) / len(tail)
    steady_pf = sum(s["PF"] for s in tail) / len(tail)
    return CycleSample(
        cycle_num=cycle_num,
        inrush_i_a=None,
        starting_pf_5s=round(starting_pf, 3),
        steady_i_a=round(steady_i, 3),
        steady_pf=round(steady_pf, 3),
        on_duration_s=round(on_duration_s, 2),
        housing_c_start=round(housing_c_start, 1),
        housing_c_end=round(housing_c_end, 1),
    )
