"""PART O (D-80) — pump-condition module (manual, no flow meter).

Rig cannot go to the pump station and the pump cannot come to the rig
(D-06 + D-95). The flow meter has been removed from the project. Pump
condition is now derived from four operator-entered numbers taken with
workshop instruments (pressure gauge + clamp meter) plus a pump ID:

    - pressure at valve fully CLOSED (bar)
    - current  at valve fully CLOSED (A)  — clamp meter, no CT loop
    - pressure at valve fully OPEN  (bar)
    - current  at valve fully OPEN  (A)  — clamp meter

Computed:

    shutoff_head_m         = pressure_closed_bar × 10.197    (EQ-30)
    shutoff_head_ratio     = shutoff_head_m / nameplate_shutoff_head_m
                              (impeller / wear-ring wear indicator)
    current_delta_a        = current_open - current_closed
    current_delta_pct      = 100 · current_delta_a / current_closed
    load_direction         = "rises_with_flow" if current_delta_a > 0
                              else "falls_with_flow"     (flag — axial-flow
                              characteristic or possible impeller damage)

Hard constraint: NO FLOW → NO HYDRAULIC POWER, NO EFFICIENCY. Both
`p_hyd_w` and `efficiency` are always `None` in the report, with a
`no_flow_available_note` stating why. At fully-closed valve, flow is
zero by definition — the "shutoff" case — so all input electrical
power dissipates as loss (churn + shaft friction); the report says so
rather than implying an efficiency.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Optional

from .config import KKTC_TZ

# EQ-07 / EQ-30: 1 bar = 10⁵ Pa; H = P/(ρ·g); water ρ ≈ 999.972 kg/m³ at 4 °C;
# g_n = 9.80665 m/s² (CGPM). 1 bar → 10.197 m of water head.
BAR_TO_M_WATER = 10.197


# Interpretive bands for the shutoff-head ratio (measured / nameplate).
# Not from a standard — no ANSI/HI table is directly applicable to a
# no-flow-meter workshop cross-check. Bands are DERIVED as a first-pass
# heuristic and MUST be labelled DERIVED in every consumer output.
SHUTOFF_RATIO_HEALTHY_MIN   = 0.90    # ≥ 90 % of nameplate = OK
SHUTOFF_RATIO_MARGINAL_MIN  = 0.75    # 75–90 % = wear / impeller degradation
                                       # < 75 % = SEVERE wear / broken vane


@dataclass
class PumpTestInput:
    pump_id: str
    pressure_closed_bar: float
    current_closed_a: float
    pressure_open_bar: float
    current_open_a: float
    nameplate_shutoff_head_m: Optional[float] = None
    dated: str = ""

    def __post_init__(self):
        if not self.dated:
            self.dated = datetime.now(KKTC_TZ).isoformat(timespec="seconds")

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class PumpCondition:
    pump_id: str
    dated: str
    inputs: dict
    shutoff_head_m: float
    shutoff_head_ratio: Optional[float]
    shutoff_verdict: str
    current_delta_a: float
    current_delta_pct: float
    load_direction: str
    load_direction_note: str
    p_hyd_w: None = None
    efficiency: None = None
    no_flow_available_note: str = (
        "Hydraulic power and pump efficiency are NOT computable on this "
        "rig — the flow meter has been removed from the project (D-95). "
        "At the shutoff (fully-closed) point, flow is zero by definition, "
        "so all input electrical power dissipates as churn + shaft "
        "friction; no efficiency figure is meaningful for that state."
    )
    shutoff_bands_note: str = (
        "shutoff_head_ratio bands (DERIVED, not from a published standard): "
        f">= {SHUTOFF_RATIO_HEALTHY_MIN:.2f} healthy, "
        f">= {SHUTOFF_RATIO_MARGINAL_MIN:.2f} marginal wear, "
        f"below that severe wear / impeller damage."
    )

    def as_dict(self) -> dict:
        return asdict(self)


def parse_decimal(text: str | float | int) -> float:
    """Turkish workshop keyboards habitually type '2,2' for 2.2. Normalise
    at the parse boundary."""
    if isinstance(text, (int, float)):
        return float(text)
    return float(str(text).strip().replace(",", "."))


def shutoff_head_m(pressure_bar: float) -> float:
    """EQ-30 / EQ-07 hydrostatic conversion."""
    return float(pressure_bar) * BAR_TO_M_WATER


def _shutoff_verdict(ratio: Optional[float]) -> str:
    if ratio is None:
        return ("NO_NAMEPLATE_REFERENCE — measured shutoff head reported "
                "as an absolute number; no manufacturer figure supplied "
                "for ratio-based wear assessment.")
    if ratio >= SHUTOFF_RATIO_HEALTHY_MIN:
        return (f"HEALTHY — shutoff head is {ratio*100:.0f}% of nameplate. "
                "Impeller and wear-ring appear intact.")
    if ratio >= SHUTOFF_RATIO_MARGINAL_MIN:
        return (f"MARGINAL_WEAR — shutoff head is {ratio*100:.0f}% of "
                "nameplate. Impeller or wear-ring is degraded; internal "
                "leakage past the wear ring is likely.")
    return (f"SEVERE_WEAR — shutoff head is {ratio*100:.0f}% of nameplate. "
            "Impeller is significantly worn OR a vane is damaged OR the "
            "wear ring is grossly out of tolerance.")


def compute_pump_condition(inputs: PumpTestInput) -> PumpCondition:
    """Assemble the PumpCondition report from operator-entered numbers.

    EQ-30 for shutoff head; ratio and current delta derived here.
    """
    if inputs.current_closed_a <= 0:
        raise ValueError("current_closed_a must be > 0 (clamp reading with "
                          "the motor energised and valve closed)")
    if inputs.pressure_closed_bar < 0 or inputs.pressure_open_bar < 0:
        raise ValueError("pressure_*_bar must be >= 0")

    head_m = shutoff_head_m(inputs.pressure_closed_bar)
    ratio: Optional[float]
    if inputs.nameplate_shutoff_head_m and inputs.nameplate_shutoff_head_m > 0:
        ratio = head_m / inputs.nameplate_shutoff_head_m
    else:
        ratio = None
    verdict = _shutoff_verdict(ratio)

    delta_a = inputs.current_open_a - inputs.current_closed_a
    delta_pct = 100.0 * delta_a / inputs.current_closed_a
    if delta_a > 0:
        direction = "rises_with_flow"
        dir_note = ("Normal centrifugal pump behaviour — current rises as "
                     "the valve opens because shaft torque rises with flow.")
    elif delta_a < 0:
        direction = "falls_with_flow"
        dir_note = ("FLAG — current falls when the valve opens. This is the "
                     "signature of an axial-flow pump OR an impeller with "
                     "broken vane / dislodged blade. Investigate.")
    else:
        direction = "flat"
        dir_note = ("Current unchanged across the valve sweep — either the "
                     "clamp meter has poor sensitivity at these load levels, "
                     "or the pump is running near a flat operating point.")

    return PumpCondition(
        pump_id=inputs.pump_id,
        dated=inputs.dated,
        inputs=inputs.as_dict(),
        shutoff_head_m=round(head_m, 3),
        shutoff_head_ratio=round(ratio, 3) if ratio is not None else None,
        shutoff_verdict=verdict,
        current_delta_a=round(delta_a, 3),
        current_delta_pct=round(delta_pct, 2),
        load_direction=direction,
        load_direction_note=dir_note,
    )


if __name__ == "__main__":
    # Ponytail self-check
    inp = PumpTestInput(
        pump_id="TEST",
        pressure_closed_bar=2.2, current_closed_a=4.0,
        pressure_open_bar=1.0,   current_open_a=5.5,
        nameplate_shutoff_head_m=22.0,
    )
    r = compute_pump_condition(inp)
    assert abs(r.shutoff_head_m - 2.2 * BAR_TO_M_WATER) < 1e-6
    assert r.load_direction == "rises_with_flow"
    print(r.shutoff_verdict)
    print(r.load_direction_note)
    # comma-decimal parse
    assert abs(parse_decimal("2,2") - 2.2) < 1e-9
    print("pump_condition self-check OK")
