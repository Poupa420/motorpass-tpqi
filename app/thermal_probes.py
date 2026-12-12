"""D-84 (PART D1) — canonical thermal-probe semantic accessors.

D-88 (2026-08-30): full identifier rename. SlowSample.T1 / .T2 / .T3 have
been renamed to .T_fan / .T_shaft / .T_cable across every consumer file
(app/ + tests/). Historical CSVs on disk still have T1/T2/T3 column
headers; the column-position-tolerant parsers in `validator.parse_line`
and the historical-JSON readers in `diagnostics.build_primitives` accept
either name.

Physical wiring on the rig has three MAX6675 K-type probes on CS pins 7/8/9.
Physical placement is fixed by the rig build (operator-confirmed 2026-08-29)
and encoded in `config.TC_LOCATIONS`:

    T_fan   — fan-exit cowl (cooling air outlet)          (former T1)
    T_shaft — shaft end-cap (perpendicular to the kapak)  (former T2)
    T_cable — cable-exit housing (winding leads exit)     (former T3)

Downstream physics modules (thermal_attribution, thermal_dynamics, PART D
diagnostics) may call `fan_of(sample) / shaft_of(sample) / cable_of(sample)`
for a semantic-only accessor, or read `.T_fan / .T_shaft / .T_cable` directly.
Both paths are equivalent post-D-88.
"""
from __future__ import annotations


def fan_of(sample) -> float:
    """Fan-exit cowl temperature (°C). Historical wire: T_fan."""
    return sample.T_fan


def shaft_of(sample) -> float:
    """Shaft end-cap temperature (°C). Historical wire: T_shaft."""
    return sample.T_shaft


def cable_of(sample) -> float:
    """Cable-exit housing temperature (°C). Historical wire: T_cable."""
    return sample.T_cable




