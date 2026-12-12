"""D-80 + PART O — pump condition tests."""
from __future__ import annotations

import pytest

from app.pump_condition import (
    BAR_TO_M_WATER,
    PumpTestInput,
    compute_pump_condition,
    parse_decimal,
    shutoff_head_m,
)


def test_shutoff_head_1_bar_is_10197_m():
    assert abs(shutoff_head_m(1.0) - 10.197) < 0.01


def test_parse_decimal_accepts_comma():
    assert abs(parse_decimal("2,2") - 2.2) < 1e-9
    assert abs(parse_decimal("2.2") - 2.2) < 1e-9
    assert abs(parse_decimal(2.2) - 2.2) < 1e-9


def test_healthy_pump_verdict():
    # Nameplate 22 m, measured 22 * 1.0 → HEALTHY
    inp = PumpTestInput(
        pump_id="P1",
        pressure_closed_bar=2.2, current_closed_a=4.0,
        pressure_open_bar=1.0,   current_open_a=5.5,
        nameplate_shutoff_head_m=22.0,
    )
    r = compute_pump_condition(inp)
    assert r.shutoff_head_ratio is not None and r.shutoff_head_ratio > 0.99
    assert "HEALTHY" in r.shutoff_verdict


def test_marginal_wear_verdict():
    # Pressure only 1.85 bar → head 18.87 m vs nameplate 22 → ratio 0.86 → marginal
    inp = PumpTestInput(
        pump_id="P2",
        pressure_closed_bar=1.85, current_closed_a=4.0,
        pressure_open_bar=1.0,    current_open_a=5.5,
        nameplate_shutoff_head_m=22.0,
    )
    r = compute_pump_condition(inp)
    assert "MARGINAL_WEAR" in r.shutoff_verdict


def test_severe_wear_verdict():
    # Pressure 1.4 bar → head 14.28 m vs 22 → ratio 0.65 → severe
    inp = PumpTestInput(
        pump_id="P3",
        pressure_closed_bar=1.4, current_closed_a=4.0,
        pressure_open_bar=0.8,   current_open_a=5.0,
        nameplate_shutoff_head_m=22.0,
    )
    r = compute_pump_condition(inp)
    assert "SEVERE_WEAR" in r.shutoff_verdict


def test_no_nameplate_gives_absolute_only():
    inp = PumpTestInput(
        pump_id="P4",
        pressure_closed_bar=2.0, current_closed_a=3.5,
        pressure_open_bar=1.0,   current_open_a=4.5,
        nameplate_shutoff_head_m=None,
    )
    r = compute_pump_condition(inp)
    assert r.shutoff_head_ratio is None
    assert "NO_NAMEPLATE_REFERENCE" in r.shutoff_verdict


def test_load_direction_rises_with_flow():
    inp = PumpTestInput(
        pump_id="P5",
        pressure_closed_bar=2.0, current_closed_a=4.0,
        pressure_open_bar=1.0,   current_open_a=5.5,
    )
    r = compute_pump_condition(inp)
    assert r.load_direction == "rises_with_flow"


def test_load_direction_falls_with_flow_flags():
    inp = PumpTestInput(
        pump_id="P6",
        pressure_closed_bar=2.0, current_closed_a=6.0,
        pressure_open_bar=1.0,   current_open_a=4.0,
    )
    r = compute_pump_condition(inp)
    assert r.load_direction == "falls_with_flow"
    assert "FLAG" in r.load_direction_note


def test_efficiency_and_hydraulic_power_always_none():
    inp = PumpTestInput(
        pump_id="P7",
        pressure_closed_bar=2.0, current_closed_a=4.0,
        pressure_open_bar=1.0,   current_open_a=5.5,
    )
    r = compute_pump_condition(inp)
    assert r.efficiency is None
    assert r.p_hyd_w is None
    assert "not computable" in r.no_flow_available_note.lower()


def test_current_closed_zero_raises():
    with pytest.raises(ValueError):
        compute_pump_condition(PumpTestInput(
            pump_id="P8",
            pressure_closed_bar=2.0, current_closed_a=0.0,
            pressure_open_bar=1.0,   current_open_a=5.5,
        ))
