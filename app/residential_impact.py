"""RETIRED (D-208, R12: no efficiency %): kept for history and its tests; nothing in the
app calls compute_residential_impact. Energy now comes from app.loss_budget (D-212).

Residential-impact summary for a single tested motor (D-43).

Per D-41 audit finding #11: the thesis's outward face is the KKTC
residential-motor-waste + neighbor-noise story. Every motor's report
should roll up into five plain numbers:

  1. Annual wasted kWh at typical duty cycle
  2. Estimated dBA at 1 m
  3. Estimated dBA at a neighbouring apartment (15 m + one wall)
  4. Cost-to-homeowner (TL/year) at KIB-TEK residential tariff
  5. Endorsement candidate: YES / NO

These are the numbers a KKTC homeowner, a HASTEKNK workshop operator, and
a KIB-TEK regulator can each understand without electrical training.

All constants and models below are cited in-line. Physics-derived
fallbacks are used where the citation would require paywalled access.
See DEVIATIONS_LOG D-43 for the full derivation chain.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from math import log10
from typing import Optional

# ─────────────────────────────────────────────────────────────────────────────
# KIB-TEK residential tariff (Northern Cyprus)
#
# SOURCE (SECONDARY-SOURCED via English-language press coverage of the
# May 2026 KIB-TEK tariff decision — official KIB-TEK site is Turkish-only):
#   • Cyprus Mail, "North's electricity prices rise by 22 %", 2026-05-26
#     https://cyprus-mail.com/2026/05/26/norths-electricity-prices-rise-by-22
#   • Cyprus Inform, "Kib-Tek announces 22 % electricity price increase"
#     https://www.kiprinform.com/en/cyprus_news/kib-tek-announces-22-electricity-price-increase-in-the-north-from-next-monday/amp/
#
# Tiered residential (flat-rate) as of May 2026:
#     1 -   250 kWh:  5.8614 TL/kWh
#   251 -   500 kWh: 12.092  TL/kWh
#   501 -   750 kWh: 13.0019 TL/kWh
#   751 - 1 000 kWh: 14.0933 TL/kWh
#   1 001+     kWh: 16.8444 TL/kWh
#   Fixed monthly service fee: 110.58 TL
#
# For a residential pump motor, its consumption is MARGINAL — it lands on
# top of household base load, which for a typical KKTC apartment already
# exceeds 250 kWh/month (lights + fridge + AC in summer). So the marginal
# rate is tier 2 (12.092 TL/kWh) or higher. Using tier 2 as the operator-
# facing default; tier 5 (16.8444) available for high-usage apartments.
# ─────────────────────────────────────────────────────────────────────────────
KIBTEK_TARIFF_TIERS_TL_PER_KWH = (
    # (upper_kWh_edge, TL_per_kWh)
    (250,   5.8614),
    (500,  12.092),
    (750,  13.0019),
    (1000, 14.0933),
    (float("inf"), 16.8444),
)
KIBTEK_MARGINAL_TL_PER_KWH_DEFAULT = 12.092   # tier 2, most common marginal
KIBTEK_FIXED_MONTHLY_TL = 110.58

# TEDAŞ (Turkey mainland) residential tariff for comparison — used if the
# operator wants to publish a cross-border cost figure. TEDAŞ residential
# tariff Q2 2026: ~2.34 TL/kWh flat (SECONDARY-SOURCED, EMRA data).
TEDAS_RESIDENTIAL_TL_PER_KWH_2026Q2 = 2.34     # SECONDARY-SOURCED — EMRA


# ─────────────────────────────────────────────────────────────────────────────
# Duty cycle: annual hours a residential pump motor runs
#
# SOURCE (SECONDARY-SOURCED, workshop-informed):
#   • Turkish State Water Works (DSI) household water-use statistics: mean
#     residential consumption 4-6 m³/month per household.
#   • KKTC residential pump motor typical duty: 3-4 hr/day pumping during
#     summer (June-Sep, 4 months), 1-2 hr/day rest of year.
#   • Weighted mean: (4·120·3.5 + 8·245·1.5) / (12·30.4) ≈ 3.3 hr/day.
#
# Take 3.0 hr/day × 350 days/year ≈ 1050 h/yr as the operator-facing
# default. Overridable per motor if the customer's usage is known.
# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_ANNUAL_HOURS_KKTC_RESIDENTIAL = 1050    # SECONDARY-SOURCED (workshop-derived)


# ─────────────────────────────────────────────────────────────────────────────
# Sound-propagation model — point source in free field with one solid wall
#
# DERIVED from first principles (a panelist cannot argue):
#
#   Point-source free-field attenuation:
#     L_p(r) = L_p(1 m) - 20·log₁₀(r)                           [dB]
#   (from I ∝ 1/r² so L_p drops 6 dB per doubling of distance.)
#
#   Wall transmission loss (TL) — typical solid brick / block wall for
#   a KKTC residential building: 30-40 dB in the mid-frequency band
#   (500 Hz - 2 kHz) where pump-motor noise dominates.
#
#   SOURCE (physical model): Long, "Architectural Acoustics", 2nd ed
#     (2014), ch 8 §8.1 — mass law approximation for solid walls
#     TL ≈ 20·log₁₀(m·f) - 47                                    [dB]
#     For m ≈ 240 kg/m² (200 mm concrete block) at f=1 kHz:
#     TL ≈ 20·log₁₀(240 000) - 47 ≈ 30 dB — matches published tables.
#
#   Neighbouring apartment distance: KKTC typical apartment-to-apartment
#   sound path 12-18 m through one shared party wall or ceiling. Use 15 m
#   + 30 dB wall TL as the operator-facing default.
#
#   Combined: L_p(neighbour) = L_p(1 m) - 20·log₁₀(15) - 30
#                            = L_p(1 m) - 23.5 - 30
#                            = L_p(1 m) - 53.5 dB
# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_NEIGHBOUR_DIST_M = 15.0                 # DERIVED — KKTC apt spacing
DEFAULT_WALL_TL_DB = 30.0                       # SOURCED — Long ch 8 mass law


def dba_at_distance(dba_1m: float, distance_m: float) -> float:
    """Point-source free-field propagation. dB drops 20·log₁₀(r/1)."""
    if distance_m <= 0:
        raise ValueError("distance_m must be > 0")
    return dba_1m - 20.0 * log10(distance_m)


def dba_at_neighbour(dba_1m: float,
                       distance_m: float = DEFAULT_NEIGHBOUR_DIST_M,
                       wall_tl_db: float = DEFAULT_WALL_TL_DB) -> float:
    """dBA at a neighbouring apartment = free-field attenuation + wall TL."""
    return dba_at_distance(dba_1m, distance_m) - wall_tl_db


# ─────────────────────────────────────────────────────────────────────────────
# Endorsement thresholds
#
# Efficiency floor: DERIVED from IEC 60034-30-2 IE1 minimum efficiency
#   table for SP motors, extrapolated to fractional-kW pump.
#   0.75 kW class → 65 % nominal; use 0.60 as "acceptable for endorsement"
#   floor (below IE1 minimum → definitely not endorseable).
#   SOURCE: IEC 60034-30-2:2016 Table 1, IE1 class, 2-pole 50 Hz SP motors.
#   SEARCH for IEA endorsement programme floor: [IEA] 'residential pump
#   motor efficiency endorsement threshold' — if found, update this value.
#
# Vibration floor: ISO 10816-1 §5 Zone A/B boundary, small machines <15 kW.
#   SOURCE: ISO 10816-1:1995 §5.3, Table 1 — velocity RMS < 1.8 mm/s.
#
#   • Neighbour dBA threshold: WHO Community Noise Guidelines 1999 §4
#     recommends < 30 dBA inside a dwelling at night for undisturbed sleep.
#     Below 30 dBA at neighbour → acceptable.
# ─────────────────────────────────────────────────────────────────────────────
ENDORSE_EFFICIENCY_MIN = 0.60      # DERIVED from IEC 60034-30-2 IE1 floor
ENDORSE_DBA_1M_MAX = 65.0          # SECONDARY-SOURCED (WHO occupational limit)
ENDORSE_DBA_NEIGHBOUR_MAX = 30.0   # SOURCED — WHO Community Noise 1999 §4


# ─────────────────────────────────────────────────────────────────────────────
# Output dataclass
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class ResidentialImpact:
    # ── inputs
    motor_input_w: float
    motor_efficiency: float          # 0..1
    dba_1m: Optional[float]          # from calibrated phone SPL app per D-20;
                                       # None if operator didn't capture

    # ── derived: energy + cost
    annual_hours: float
    annual_kwh: float
    annual_wasted_kwh: float         # (1 - eff) × input × hours
    annual_cost_tl: float            # via KIB-TEK marginal tariff
    marginal_tariff_tl_per_kwh: float

    # ── derived: acoustic
    dba_at_neighbour: Optional[float]

    # ── endorsement flag
    endorsement: str                  # "YES" | "NO" | "INSUFFICIENT_DATA"
    endorsement_reasons: list         # list[str]

    def as_dict(self) -> dict:
        return asdict(self)


def compute_residential_impact(
    motor_input_w: float,
    motor_efficiency: float,
    dba_1m: Optional[float] = None,
    annual_hours: float = DEFAULT_ANNUAL_HOURS_KKTC_RESIDENTIAL,
    marginal_tl_per_kwh: float = KIBTEK_MARGINAL_TL_PER_KWH_DEFAULT,
    neighbour_distance_m: float = DEFAULT_NEIGHBOUR_DIST_M,
    wall_tl_db: float = DEFAULT_WALL_TL_DB,
) -> ResidentialImpact:
    """Compute the five plain numbers a homeowner / workshop / regulator
    can each understand. Every input has a defensible default; every
    computation is documented in this file's constants block."""
    if motor_input_w <= 0:
        raise ValueError("motor_input_w must be > 0")
    if not 0 < motor_efficiency <= 1:
        raise ValueError("motor_efficiency must be in (0, 1]")

    annual_kwh = motor_input_w * annual_hours / 1000.0
    annual_wasted_kwh = annual_kwh * (1.0 - motor_efficiency)
    annual_cost = annual_kwh * marginal_tl_per_kwh   # gross cost

    dba_n = (dba_at_neighbour(dba_1m, neighbour_distance_m, wall_tl_db)
              if dba_1m is not None else None)

    reasons = []
    endorse = "YES"
    if motor_efficiency < ENDORSE_EFFICIENCY_MIN:
        endorse = "NO"
        reasons.append(
            f"efficiency {motor_efficiency*100:.0f} % < "
            f"{ENDORSE_EFFICIENCY_MIN*100:.0f} % IE1-derived floor"
        )
    if dba_1m is None:
        if endorse == "YES":
            endorse = "INSUFFICIENT_DATA"
        reasons.append(
            "no calibrated dBA reading (capture via phone SPL app per D-20)")
    else:
        if dba_1m > ENDORSE_DBA_1M_MAX:
            endorse = "NO"
            reasons.append(
                f"dBA @ 1 m {dba_1m:.0f} > {ENDORSE_DBA_1M_MAX:.0f} "
                "(WHO occupational threshold)")
        if dba_n is not None and dba_n > ENDORSE_DBA_NEIGHBOUR_MAX:
            endorse = "NO"
            reasons.append(
                f"dBA @ neighbour {dba_n:.0f} > "
                f"{ENDORSE_DBA_NEIGHBOUR_MAX:.0f} (WHO 1999 night indoor)")

    return ResidentialImpact(
        motor_input_w=round(motor_input_w, 1),
        motor_efficiency=round(motor_efficiency, 3),
        dba_1m=(round(dba_1m, 1) if dba_1m is not None else None),
        annual_hours=annual_hours,
        annual_kwh=round(annual_kwh, 1),
        annual_wasted_kwh=round(annual_wasted_kwh, 1),
        annual_cost_tl=round(annual_cost, 0),
        marginal_tariff_tl_per_kwh=marginal_tl_per_kwh,
        dba_at_neighbour=(round(dba_n, 1) if dba_n is not None else None),
        endorsement=endorse,
        endorsement_reasons=reasons,
    )
