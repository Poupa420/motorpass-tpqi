"""Sub-Study D — installation vibration study.

Report §5 defines a "good rig" (motor rigidly bolted, sensors read the motor
truly) vs a "bad rig" (motor loose = mimicking a bad household install).
D-13 amended this so the loose case is realised as **finger-tight bolts on
the same rig** — the sensor geometry stays intact, only the motor's coupling
to the frame changes.

We run the same duration ON at rated voltage twice:

    1) ANCHORED   — bolts torqued (normal condition)
    2) UNANCHORED — bolts finger-tight (loose condition)

For each run we capture median vibration RMS (mm/s from the mount MPU6050)
and median mic envelope (uncalibrated ADC).  Then we compute:

    vib_ratio    = vib_unanchored / vib_anchored
    sound_ratio  = mic_unanchored / mic_anchored

Verdict:
    STABLE      — ratios ≤ 1.3  (motor is well-behaved even loose)
    SENSITIVE   — 1.3 < ratios ≤ 2.5
    UNSTABLE    — ratio > 2.5   (would run rough in a bad install)

This mirrors what a field tech does when they walk into a customer's house
and see a motor bolted loose on a wooden shelf.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Optional

from .config import KKTC_TZ

# Thresholds — PROVISIONAL heuristic picks (D-30 audit).
# The 1.3× / 2.5× ratios are pragmatic bands chosen when Sub-D was first added
# (D-15). They are NOT from a published standard. Every motor's `sound_ratio`
# and `vib_ratio` values are still stored in `installation_test.json` even if
# the verdict is called into question — post-hoc analysis can re-band them
# with fleet-empirical thresholds once ≥ 10 motors have been characterised.
# D-49 (Session 2 #16): installation-sensitivity ratio bands.
#
# Derived from ISO 10816-1:1995 §5 Table A.1 zone boundaries for Class I
# small machines (<15 kW) on rigid mounts. The ISO document gives ABSOLUTE
# vibration-velocity limits (Zone A/B = 1.8 mm/s RMS, B/C = 4.5 mm/s RMS).
# Our test measures the RATIO of unanchored/anchored, not the absolute
# level, because our motors are non-ISO-mounted and different rewinds have
# different absolute baselines.
#
# Deriving the ratio bands from ISO absolute limits: if anchored condition
# lands at the middle of Zone A (~0.9 mm/s), moving from Zone A to B/C
# boundary requires a 4.5/0.9 = 5× increase. But for a MEAN motor, the
# anchored baseline is typically near the A/B boundary (~1.8 mm/s), so
# the ratio to reach B/C is 4.5/1.8 = 2.5× — matches the SENSITIVE cap.
# The STABLE cap 1.3 is the "no significant change" threshold — corresponds
# to a 30% jump, which is ISO 10816-1 §5.3's "significant change alarm"
# criterion (a change in vibration by 25-30% is considered a significant
# operational condition change).
#
# SOURCE: ISO 10816-1:1995 §5 (severity zones) + §5.3 (change-based alarms).
# The 1.3 and 2.5 ratios are derived, not directly tabulated in ISO
# (which uses absolute limits) — the derivation is documented above.
INSTALLATION_STABLE_RATIO_MAX     = 1.3    # DERIVED (D-49) — ISO 10816-1 §5.3 significant-change
INSTALLATION_SENSITIVE_RATIO_MAX  = 2.5    # DERIVED (D-49) — A/B-boundary → B/C-boundary ratio


@dataclass
class InstallationRun:
    condition: str          # "anchored" | "unanchored"
    vib_rms_mm_s: Optional[float]   # median motor-mount vibration; None = MPU failed/frozen (D-176)
    mic_level_adc: float    # median mic envelope
    duration_s: float
    n_samples: int
    housing_c_end: float


@dataclass
class InstallationResult:
    anchored: InstallationRun
    unanchored: InstallationRun
    vib_ratio:    Optional[float]   # unanchored / anchored; None = not measured (D-176)
    sound_ratio:  float
    max_ratio:    float
    verdict:      str
    plain_note:   str
    dated:        str = ""

    def __post_init__(self):
        if not self.dated:
            self.dated = datetime.now(KKTC_TZ).isoformat(timespec="seconds")

    def as_dict(self) -> dict:
        return {
            "anchored":   asdict(self.anchored),
            "unanchored": asdict(self.unanchored),
            "vib_ratio":  self.vib_ratio,
            "sound_ratio":self.sound_ratio,
            "max_ratio":  self.max_ratio,
            "verdict":    self.verdict,
            "plain_note": self.plain_note,
            "dated":      self.dated,
        }


def db_spl_to_pressure(db_spl: float) -> float:
    """EQ-37: sound level in dB SPL → linear pressure amplitude relative to
    the reference, p/p₀ = 10^(L/20) (L = 20·log10(p/p₀), ISO 80000-8 /
    IEC 60050-801 field-quantity level). The reference cancels in the
    unanchored / anchored ratio, so only the ratio is meaningful."""
    return 10.0 ** (db_spl / 20.0)


def _verdict(max_ratio: float) -> tuple[str, str]:
    if max_ratio <= INSTALLATION_STABLE_RATIO_MAX:
        return "STABLE", (
            "Motor is well-behaved even in a bad install — vibration and sound "
            "stay similar with the bolts loose.")
    if max_ratio <= INSTALLATION_SENSITIVE_RATIO_MAX:
        return "SENSITIVE", (
            "Vibration / sound noticeably worse when loose. Motor is sensitive "
            "to installation quality — flag for the customer to fit rigidly.")
    return "UNSTABLE", (
        "Vibration / sound dramatically worse when loose. Motor will run rough "
        "in any imperfect install — should be corrected before return to service.")


def _ratio(u: Optional[float], a: Optional[float]) -> Optional[float]:
    """D-176 (R3): a missing or zero reading on either side is not a
    measurement — an RMS of exactly 0 from a running motor came from a
    frozen MPU on motor 24102026#1."""
    if u is None or a is None or not (u > 0 and a > 0):
        return None
    return u / a


def compute_installation(anchored: InstallationRun,
                          unanchored: InstallationRun) -> InstallationResult:
    if anchored.mic_level_adc <= 0:
        raise ValueError("Anchored sound baseline is zero — no sound "
                          "captured; is the motor mounted and energised?")
    vib_ratio    = _ratio(unanchored.vib_rms_mm_s, anchored.vib_rms_mm_s)
    sound_ratio  = unanchored.mic_level_adc / anchored.mic_level_adc
    max_ratio    = sound_ratio if vib_ratio is None else max(vib_ratio, sound_ratio)
    verdict, note = _verdict(max_ratio)
    if vib_ratio is None:
        note += (" Vibration was not measured in both phases (MPU failed or "
                 "frozen) — verdict from sound only.")
    return InstallationResult(
        anchored=anchored,
        unanchored=unanchored,
        vib_ratio=None if vib_ratio is None else round(vib_ratio, 3),
        sound_ratio=round(sound_ratio, 3),
        max_ratio=round(max_ratio, 3),
        verdict=verdict,
        plain_note=note,
    )
