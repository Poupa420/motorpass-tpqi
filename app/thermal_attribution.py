"""D-84 (PART D3 + D6) — three-channel thermal-loss attribution + CEI.

Per EQ-21 in the equation register:

    θ_mech  = dT_shaft − mean(dT_fan, dT_cable)
    θ_elec  = dT_cable − mean(dT_fan, dT_shaft)
    θ_rotor = dT_fan   − mean(dT_cable, dT_shaft)

Physical basis (constructive definition, no external citation — see EQ-21):
  * Bearing friction and windage originate at the end shields and conduct
    into the end cap → T_shaft.
  * Copper + core losses are co-located in the stator and conduct out along
    the leads → T_cable.
  * Rotor loss (substantially the backward-field component in a single-phase
    machine, per Veinott) crosses the air gap and is carried out by cooling
    airflow → T_fan.

CRITICAL: the three channels sum to exactly zero by construction. Never divide
by their sum. Individual dT values can be negative (motor #2's dT_fan was
−1.25 K). For any normalised form use θ / Σ|θ|. Emit the channels also as a
z-score triple and as an ordinal rank. `_verify_sum_to_zero` is called in
demo() and re-verified analytically in equation_register.EQ-21.

Until the tested fleet reaches n ≥ 6, rank within the tested set only.
No absolute thresholds (per R4).

CEI (EQ-22 — DERIVED, no primary source):

    CEI = (T_fan − T_amb) / (mean(T_cable, T_shaft) − T_amb)

Dimensionless indicator of how much heat reaches the fan-exit relative to
the housing. CEI ↑ ⇒ more effective heat removal by airflow.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass
class ThermalAttribution:
    dT_fan: float
    dT_shaft: float
    dT_cable: float
    theta_mech: float           # bearing / windage — signal at shaft
    theta_elec: float           # copper + core — signal at cable exit
    theta_rotor: float          # rotor / backward-field — signal at fan exit
    sum_check: float            # |θ_mech + θ_elec + θ_rotor|; must be < 1e-9
    # Normalised form (use only when |Σ|θ|| > 0)
    frac_mech: float | None
    frac_elec: float | None
    frac_rotor: float | None
    # Z-score triple — each channel minus fleet mean, over fleet stdev.
    # None until enough fleet data (n ≥ 6). Set by the caller who has fleet
    # statistics on hand; here we keep the shape for the JSON schema.
    z_mech: float | None = None
    z_elec: float | None = None
    z_rotor: float | None = None
    # Ordinal rank within the tested fleet, likewise None until n ≥ 6.
    rank_mech: int | None = None
    rank_elec: int | None = None
    rank_rotor: int | None = None
    # Cooling-effectiveness index (EQ-22)
    cei: float | None = None
    fleet_size_at_report: int = 0
    scope_note: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def compute_attribution(dT_fan: float, dT_shaft: float, dT_cable: float,
                        T_fan_end: float | None = None,
                        T_cable_end: float | None = None,
                        T_shaft_end: float | None = None,
                        T_ambient: float | None = None,
                        fleet_size: int = 0) -> ThermalAttribution:
    """Compute per-motor thermal attribution + CEI.

    Args:
        dT_fan, dT_shaft, dT_cable: rise-above-start (K) at the three probes.
        T_fan_end, T_cable_end, T_shaft_end: end-of-test absolute (°C), for CEI.
        T_ambient: end-of-test ambient (°C), for CEI.
        fleet_size: number of motors tested so far. Below 6, all absolute
                    verdicts are suppressed per R4 (rank within fleet only).
    """
    theta_mech  = dT_shaft - 0.5 * (dT_fan   + dT_cable)
    theta_elec  = dT_cable - 0.5 * (dT_fan   + dT_shaft)
    theta_rotor = dT_fan   - 0.5 * (dT_cable + dT_shaft)
    s = theta_mech + theta_elec + theta_rotor
    denom = abs(theta_mech) + abs(theta_elec) + abs(theta_rotor)
    if denom > 0:
        frac_m = theta_mech  / denom
        frac_e = theta_elec  / denom
        frac_r = theta_rotor / denom
    else:
        frac_m = frac_e = frac_r = None

    cei = None
    if (T_fan_end is not None and T_cable_end is not None
            and T_shaft_end is not None and T_ambient is not None):
        housing_mean = 0.5 * (T_cable_end + T_shaft_end)
        denom_cei = housing_mean - T_ambient
        if abs(denom_cei) > 1e-6:
            cei = (T_fan_end - T_ambient) / denom_cei

    scope = (
        f"Sum-to-zero identity: |Σθ| = {abs(s):.3e} K (must be < 1e-9). "
        f"Fleet size = {fleet_size}."
    )
    if fleet_size < 6:
        scope += (
            " Under n < 6 threshold — no absolute verdicts (R4). Report "
            "channels as ranks within the tested set, not absolute magnitudes."
        )

    return ThermalAttribution(
        dT_fan=round(dT_fan, 3),
        dT_shaft=round(dT_shaft, 3),
        dT_cable=round(dT_cable, 3),
        theta_mech=round(theta_mech, 3),
        theta_elec=round(theta_elec, 3),
        theta_rotor=round(theta_rotor, 3),
        sum_check=round(abs(s), 12),
        frac_mech=round(frac_m, 3) if frac_m is not None else None,
        frac_elec=round(frac_e, 3) if frac_e is not None else None,
        frac_rotor=round(frac_r, 3) if frac_r is not None else None,
        cei=round(cei, 3) if cei is not None else None,
        fleet_size_at_report=fleet_size,
        scope_note=scope,
    )


def _verify_sum_to_zero() -> None:
    """PART D3 mandate: |Σθ| must be exactly zero by construction."""
    for case in [(12.0, 8.0, -1.25), (0.0, 0.0, 0.0), (5.0, 5.0, 5.0),
                 (10.0, -3.0, 20.0)]:
        r = compute_attribution(*case)
        assert r.sum_check < 1e-9, (case, r.sum_check)


if __name__ == "__main__":
    _verify_sum_to_zero()
    r = compute_attribution(
        dT_fan=-1.25, dT_shaft=2.0, dT_cable=9.8,
        T_fan_end=39.0, T_shaft_end=40.0, T_cable_end=48.0, T_ambient=36.7,
        fleet_size=2,
    )
    print(f"θ_mech={r.theta_mech}  θ_elec={r.theta_elec}  θ_rotor={r.theta_rotor}")
    print(f"|Σθ| = {r.sum_check:.3e}   fracs: m={r.frac_mech} e={r.frac_elec} r={r.frac_rotor}")
    print(f"CEI = {r.cei}")
    print(r.scope_note)
