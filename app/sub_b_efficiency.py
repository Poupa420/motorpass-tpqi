"""RETIRED (D-208, R12: every test runs uncoupled, no dynamometer, no efficiency %): the
pump-as-dynamometer step is no longer reachable (TestScreen._coupled is always False).

Sub-Study B — efficiency from pump hydraulics (deviation D-11).

Two-state protocol matching the workshop's binary valves (D-12):

    Valve CLOSED (dead-head, ≤30 s):  measure bar_closed, P_in
    Valve OPEN  (free flow):          measure bar_open, P_in, flow rate

    P_hydraulic = ρ · g · H · Q          where H (m) ≈ bar_open · 10.2
    η_combined  = P_hydraulic / P_in     (motor+pump combined)

The combined figure is a rough anchor — not dyno-grade. It's still enough to
correlate LOW/MED/HIGH TPQI bands against measured efficiency across the
sample.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime

from .config import G_MS2, KKTC_TZ, WATER_DENSITY_KG_M3


@dataclass
class SubBResult:
    p_in_closed_w: float          # avg P_in during dead-head
    bar_closed:    float          # gauge reading at closed valve
    p_in_open_w:   float          # avg P_in during free flow
    bar_open:      float          # gauge reading at open valve
    flow_lpm:      float          # avg flow rate, litres/min
    head_m:        float          # H from bar_open
    q_m3_s:        float          # Q in SI
    p_hyd_w:       float          # hydraulic power
    eff_combined:  float          # % (motor+pump combined)
    dated:         str = ""
    notes:         str = ""

    def __post_init__(self):
        if not self.dated:
            self.dated = datetime.now(KKTC_TZ).isoformat(timespec="seconds")

    def as_dict(self) -> dict:
        return asdict(self)


def _bar_to_head_m(bar: float) -> float:
    """D-107 (Prompt 2 §Q): delegates to app.pump_condition.shutoff_head_m
    to keep the bar → m-of-water identity single-owner (R6). The
    underlying constant BAR_TO_M_WATER = 10.197 lives in pump_condition.
    Kept as a thin wrapper for backward-compat with existing callers."""
    from .pump_condition import shutoff_head_m
    return shutoff_head_m(bar)


def compute_sub_b(p_in_closed_w: float, bar_closed: float,
                   p_in_open_w: float,   bar_open: float,
                   flow_lpm: float) -> SubBResult:
    """Compute combined pump-hydraulic efficiency from the two anchor states."""
    if p_in_open_w <= 0:
        raise ValueError("P_in (open) must be > 0")
    head_m = _bar_to_head_m(bar_open)
    q_m3_s = flow_lpm / 60_000.0                          # L/min → m³/s
    p_hyd  = WATER_DENSITY_KG_M3 * G_MS2 * head_m * q_m3_s
    eff    = 100.0 * p_hyd / p_in_open_w                 # %
    notes = []
    if bar_closed < bar_open:
        notes.append("bar_closed < bar_open — check gauge; usually inverted")
    if eff > 100:
        notes.append("η > 100 % impossible — likely calibration error in flow or PZEM")
    if eff < 5:
        notes.append("η very low — check for air in line, blocked filter, or valve leak")
    return SubBResult(
        p_in_closed_w=round(p_in_closed_w, 1),
        bar_closed=round(bar_closed, 2),
        p_in_open_w=round(p_in_open_w, 1),
        bar_open=round(bar_open, 2),
        flow_lpm=round(flow_lpm, 2),
        head_m=round(head_m, 2),
        q_m3_s=round(q_m3_s, 6),
        p_hyd_w=round(p_hyd, 1),
        eff_combined=round(eff, 1),
        notes="; ".join(notes),
    )


def recommend_sub_b(tpqi_band: str, has_pump: bool) -> tuple[bool, str, str]:
    """Should the operator run Sub-B on this motor?

    Returns (offer, prompt_style, message).
    prompt_style: 'green' (recommended) / 'neutral' (data-expansion) / 'skip'.
    """
    if not has_pump:
        return False, "skip", "Motor arrived without a pump — Sub-B not applicable."
    if tpqi_band == "HIGH":
        return True, "green", "Recommended — validate the HIGH classification with a real efficiency number."
    # MED / LOW → offered but as data expansion, per project lead's steer.
    return True, "neutral", (
        "Optional. Runs the same 2-state pump protocol so LOW/MED motors "
        "still contribute an efficiency data point to the master dataset.")
