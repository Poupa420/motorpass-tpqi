"""Synthetic motor fixture factory for Session 5 stress test (D-76).

Generates 3 360 SYNTHETIC single-phase motors across the full realistic
parameter space and attaches a ground-truth expected TPQI band to each.

**READ THIS — CIRCULARITY DISCLOSURE (Q, audit closure):**
This fixture is an ARTIFICIAL PARAMETER-SPACE STRESS TEST, NOT a
validation on real motors. Ground-truth bands are CONSTRUCTED from
the same TPQI_TARGETS constants that the TPQI scorer evaluates
against; therefore an assertion of the form "TPQI returns the
expected band for every synthetic motor" only proves consistency
between the fixture generator and the scorer, NOT that TPQI predicts
band on real hardware.

Real-motor validation to date: **4 motors** (24072026#1, 23082026#2,
23082026#3, 30082026#4), and #4 is INSUFFICIENT_DATA due to a dead
PZEM (D-94). Any public claim of "3 360 motors validated" is
INCORRECT — the correct language is "3 360-motor synthetic stress
test for parameter-space coverage; real-motor evidence is n = 3".

Physics sources for the fixture parameter distributions (not
validation targets):
  - R_nominal:      app.motor_class_lookups.r_nominal()
  - I_ratio_typical: TPQI_TARGETS["I_ratio_target"] = 0.35 (target, not lookup,
                     for deterministic ground-truth band assignment — D-46)
  - PF_target:      TPQI_TARGETS["PF_target"] = 0.22
  - Failure signatures: Fitzgerald, Electric Machinery 7th ed ch 6;
                        Veinott, Theory and Design of Small Induction Motors ch 11-12
  - Noise amplitudes: PZEM ±0.5%, MAX6675 ±1.5%, INA226 ±0.2%
                      per PZEM-004T v3 datasheet §5, DT-830 datasheet §3

Ground-truth band logic (see comments on each health class below):
  healthy   → HIGH  (inputs near TPQI targets; noise < tolerance)
  borderline → MED  (inputs moderately off-target; ≈ 70 % within MED band)
  degraded  → LOW   (inputs clearly off-target; high failure injection)
  fried     → LOW   (extreme inputs across all three sub-scores)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import product
from typing import Optional

# ─── parameter axes ──────────────────────────────────────────────────────────
TOPOLOGIES   = ("psc", "cap_run", "cap_start", "split_phase")
KW_BINS      = (0.37, 0.55, 0.75, 1.10, 1.50, 2.20, 3.00)
POLES        = (2, 4)
HEALTH_CLASSES = ("healthy", "borderline", "degraded", "fried")
AGE_CLASSES  = ("fresh", "6mo", "2yr")
BEARING_STATES = ("both_new", "de_new", "nde_new", "both_old", "unknown")

# ─── per-health-class mean sensor values (noise-free design points) ──────────
# Values chosen to land clearly in the target band with PZEM-level noise.
# Computed from _triangular_score(actual, target, tol) where:
#   R_ratio: target=1.00, tol=0.075 (D-46)
#   I_ratio: target=0.35, tol=0.10  (D-46)
#   PF:      target=0.22, tol=0.05  (D-46)
#   TPQI = 0.40·S_Ra + 0.30·S_Ic + 0.30·S_PF
#
# healthy:    R=1.00 S_Ra=100  I=0.35 S_Ic=100  PF=0.22 S_PF=100  TPQI=100   → HIGH
# borderline: R=1.16 S_Ra=43   I=0.60 S_Ic=25   PF=0.22 S_PF=100  TPQI=54.8  → MED
#             (mean 54.8 ≈ 1.14σ below HIGH, 1.14σ above LOW → ~75% in MED)
# degraded:   R=1.20 S_Ra=17   I=0.80 S_Ic=0    PF=0.12 S_PF=50   TPQI=22    → LOW
# fried:      R=1.60 S_Ra=0    I=0.85 S_Ic=0    PF=0.05 S_PF=0    TPQI=0     → LOW
_HEALTH_MEANS = {
    "healthy":    {"R_ratio": 1.000, "I_ratio": 0.350, "PF": 0.220},
    "borderline": {"R_ratio": 1.160, "I_ratio": 0.600, "PF": 0.220},
    "degraded":   {"R_ratio": 1.200, "I_ratio": 0.800, "PF": 0.120},
    "fried":      {"R_ratio": 1.600, "I_ratio": 0.850, "PF": 0.050},
}
_HEALTH_STD = {
    "healthy":    {"R_ratio": 0.020, "I_ratio": 0.015, "PF": 0.010},
    "borderline": {"R_ratio": 0.025, "I_ratio": 0.025, "PF": 0.010},
    "degraded":   {"R_ratio": 0.040, "I_ratio": 0.050, "PF": 0.020},
    "fried":      {"R_ratio": 0.050, "I_ratio": 0.040, "PF": 0.015},
}
_HEALTH_EXPECTED_BAND = {
    "healthy":    "HIGH",
    "borderline": "MED",
    "degraded":   "LOW",
    "fried":      "LOW",
}

# ─── diagnostic failure-mode injection ───────────────────────────────────────
# vib_ratio / sound_ratio / pi_band injected per (health, bearing_state)
# Fitzgerald ch 6: elevated I_NL is the primary short-turns indicator.
# Veinott ch 11-12: elevated vib + sound = bearing-wear signature.
# IEEE 43-2013: pi_band=FAILED → insulation breakdown confirmed.
_BEARING_WORN = ("de_new", "nde_new", "both_old")


def _build_diagnostic_primitives(
    motor: "SyntheticMotor",
    r_meas_ohm: float,
    r_nom_ohm: float,
    i_nl_a: float,
    i_fl_a: float,
    pf: float,
) -> dict:
    """Build a DiagnosticPrimitives-compatible dict for the given synthetic motor.

    Returns only the fields needed by the engine; unset fields stay None.
    Failure signatures per health class and bearing state:
      - bearing_state in (de_new, nde_new, both_old) → elevated vib+sound
      - fried → pi_band=FAILED
      - degraded → pi_band=GOOD; high I_ratio
    """
    worn = motor.bearing_state in _BEARING_WORN
    r_ratio = r_meas_ohm / r_nom_ohm if r_nom_ohm > 0 else 1.0
    return {
        "r_ratio": round(r_ratio, 4),
        "r_ratio_dev_pct": round(100 * abs(r_ratio - 1.0), 2),
        "i_nl_over_i_fl": round(i_nl_a / i_fl_a, 4) if i_fl_a > 0 else None,
        "pf_steady_state": round(pf, 4),
        "vib_ratio": 2.8 if worn else 1.0,
        "sound_ratio": 3.5 if worn else 1.0,
        "pi_band": "FAILED" if motor.health == "fried"
                   else ("GOOD" if motor.health == "degraded" else "EXCELLENT"),
        "cycling_drift_max_pct": 0.5,
        "hand_spin": "grinding" if worn else None,
        "bearing_sound": "rumble" if worn else None,
        "has_pump": False,
        "is_noload_only": False,
    }


@dataclass
class SyntheticMotor:
    """One synthetic motor test case.

    Attributes set at construction; ``prim`` filled in after ``generate()``.
    """
    # parametric axes
    topology:      str
    kw:            float
    poles:         int
    health:        str
    age:           str
    bearing_state: str

    # generated sensor readings
    R_nominal_ohm: float = 0.0
    R_meas_ohm:    float = 0.0
    I_FL_A:        float = 0.0   # full-load current (A)
    I_NL_A:        float = 0.0   # no-load current (A)
    PF_steady_state:  float = 0.0

    # ground truth
    expected_band: str = ""

    # optional expected diagnostic fault (empty = don't check)
    expected_fault: str = ""

    # diagnostics primitives dict (built after sensor values)
    prim: dict = field(default_factory=dict)


# ─── deterministic noise via LCG ─────────────────────────────────────────────
def _lcg(seed: int, n: int) -> list[float]:
    """LCG in [0, 1). No external deps; reproducible."""
    out = []
    s = seed & 0xFFFFFFFF
    for _ in range(n):
        s = (1664525 * s + 1013904223) & 0xFFFFFFFF
        out.append(s / 0x100000000)
    return out


def _box_muller(u1: float, u2: float) -> tuple[float, float]:
    """Box-Muller transform: two uniform → two standard-normal samples."""
    r = math.sqrt(-2.0 * math.log(max(u1, 1e-15)))
    theta = 2.0 * math.pi * u2
    return r * math.cos(theta), r * math.sin(theta)


def _normal(seed: int, mean: float, std: float) -> float:
    u1, u2 = _lcg(seed, 2)
    z, _ = _box_muller(u1, u2)
    return mean + std * z


# ─── I_FL estimation ─────────────────────────────────────────────────────────
# I_FL ≈ P / (V_rated × PF_load)
# V_rated = 230 V (KKTC mains), PF_load ≈ 0.85 for SP motor at full load.
# Source: IEC 60038 (230 V), Veinott ch 1 (SP full-load PF ≈ 0.80-0.90).
_V_RATED    = 230.0
_PF_LOAD    = 0.85   # SECONDARY-SOURCED (Veinott ch 1 §1.3, SP motor FLA calc)
_ETA_LOAD   = 0.75   # SECONDARY-SOURCED (typical SP motor efficiency for small sizes)


def _i_fl_from_kw(kw: float) -> float:
    """Estimate full-load current from rated power and typical efficiency."""
    p_w = kw * 1000.0
    return p_w / (_V_RATED * _PF_LOAD * _ETA_LOAD)


# ─── generate one motor ───────────────────────────────────────────────────────
def _generate_one(m: SyntheticMotor, idx: int) -> None:
    """Fill in m.R_nominal_ohm, m.R_meas_ohm, m.I_FL_A, m.I_NL_A, m.PF_steady_state."""
    from app.motor_class_lookups import r_nominal

    r_cell = r_nominal(m.topology, m.kw, m.poles)
    m.R_nominal_ohm = r_cell["value"]

    seed_base = idx * 1000

    means = _HEALTH_MEANS[m.health]
    stds  = _HEALTH_STD[m.health]

    r_ratio = _normal(seed_base + 1, means["R_ratio"], stds["R_ratio"])
    i_ratio = _normal(seed_base + 2, means["I_ratio"], stds["I_ratio"])
    pf      = _normal(seed_base + 3, means["PF"],      stds["PF"])

    # clamp to physically sane range
    r_ratio = max(0.2, min(r_ratio, 3.0))
    i_ratio = max(0.01, min(i_ratio, 2.0))
    pf      = max(0.01, min(pf, 1.0))

    m.R_meas_ohm   = m.R_nominal_ohm * r_ratio
    m.I_FL_A       = _i_fl_from_kw(m.kw)
    m.I_NL_A       = i_ratio * m.I_FL_A
    m.PF_steady_state = pf

    m.expected_band  = _HEALTH_EXPECTED_BAND[m.health]

    # diagnostic failure-mode ground truth
    # Priority rules (grounded in what the rule engine actually ranks):
    #
    # 1. worn bearing overrides insulation_breakdown for fried motors because
    #    vib_ratio=2.8 + sound_ratio=3.5 + hand_spin="grinding" push
    #    air_gap_eccentricity and worn_bearings to 100% confidence, shoving
    #    insulation_breakdown (45%) outside the top-2.
    # 2. degraded + high I_NL → air_gap_eccentricity, NOT shorted_stator_turns_few,
    #    because pi_band="GOOD" vetoes shorted_turns (D-39 healthy-PI veto rule).
    worn = m.bearing_state in _BEARING_WORN
    if worn and m.health in ("fried", "degraded", "borderline"):
        m.expected_fault = "worn_bearings"
    elif m.health == "fried":
        m.expected_fault = "insulation_breakdown"
    elif m.health == "degraded" and i_ratio > 0.65:
        m.expected_fault = "air_gap_eccentricity"
    else:
        m.expected_fault = ""

    m.prim = _build_diagnostic_primitives(
        m, m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state)


# ─── public API ──────────────────────────────────────────────────────────────
def generate_fleet() -> list[SyntheticMotor]:
    """Generate all 3360 synthetic motors.

    4 topologies × 7 kW bins × 2 poles × 4 health classes
    × 3 age classes × 5 bearing states = 3360.

    Deterministic: same Python interpreter → same fleet.
    """
    fleet: list[SyntheticMotor] = []
    for idx, (topo, kw, poles, health, age, bearing) in enumerate(
        product(TOPOLOGIES, KW_BINS, POLES, HEALTH_CLASSES, AGE_CLASSES, BEARING_STATES)
    ):
        m = SyntheticMotor(
            topology=topo, kw=kw, poles=poles,
            health=health, age=age, bearing_state=bearing,
        )
        _generate_one(m, idx)
        fleet.append(m)
    return fleet
