"""Reference heating curves for single-phase induction motors.

Purpose: log measured temperature-rise-over-time for every test and compare
against industry reference bands defined in config.py. Enables downstream
analysis (does this motor heat faster than a healthy reference?) without
having to store the reference numbers in every JSON.

Not used in the live TPQI score — this is a diagnostic layer that becomes
scoreable once we have N motors of data to compute the per-model reference.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .config import (
    # D-41 audit-fix #13: post-D-39 rename. Old name kept as alias in config.
    EXCESSIVE_HEATING_ALERT_C_PER_MIN,
    NOLOAD_RISE_MAX_C,
    NOLOAD_RISE_MIN_C,
    NOLOAD_RISE_WINDOW_S,
    OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN,
    OPRUN_INITIAL_SLOPE_MIN_C_PER_MIN,
    OPRUN_RISE_EQUIL_MAX_C,
    OPRUN_RISE_EQUIL_MIN_C,
    OPRUN_TIME_TO_EQUIL_MAX_S,
    OPRUN_TIME_TO_EQUIL_MIN_S,
    TC_LOCATIONS,
)


@dataclass
class HeatingReport:
    """Captured heating-rate summary for one test window."""
    test_kind: str                 # "noload" | "operational"
    duration_s: float
    tamb_start_c: float | None      # D-155: None = no ambient measured (R3)
    tamb_end_c: float | None
    # Per-sensor delta_T at end of test (final − starting temperature)
    dT_t_fan_c: float
    dT_t_shaft_c: float
    dT_t_cable_c: float
    # Slope in °C per minute (final − start) / duration_min, per sensor
    slope_t_fan_c_per_min: float
    slope_t_shaft_c_per_min: float
    slope_t_cable_c_per_min: float
    # Verdict lines — human-readable comparisons against reference bands
    verdicts: list[str]
    # Static context — TC locations + references — so historical data is
    # self-describing without reading config.py.
    reference: dict

    def as_dict(self) -> dict:
        return asdict(self)


def _slope(dT_c: float, dur_s: float) -> float:
    """EQ-38: heating slope ΔT / Δt in °C/min. User decision (D-185): always a
    logged number, never NaN — 0.0 = temperature stable. A window with no
    elapsed time also logs 0.0; its verdict says so (never 'healthy')."""
    if not dur_s > 0:
        return 0.0
    return dT_c / (dur_s / 60.0)


def compute_heating_report(test_kind: str,
                             duration_s: float,
                             T_fan_start: float, T_fan_end: float,
                             T_shaft_start: float, T_shaft_end: float,
                             T_cable_start: float, T_cable_end: float,
                             TAMB_start: float | None, TAMB_end: float | None,
                             ) -> HeatingReport:
    """Build a heating report + verdicts by comparing to reference bands."""
    dT1 = T_fan_end - T_fan_start
    dT2 = T_shaft_end - T_shaft_start
    dT3 = T_cable_end - T_cable_start
    s1 = _slope(dT1, duration_s)
    s2 = _slope(dT2, duration_s)
    s3 = _slope(dT3, duration_s)
    verdicts: list[str] = []

    if test_kind == "noload":
        # Compare the peak of (dT1,dT2,dT3) against NOLOAD_RISE band.
        # Reference is defined for 5 min — normalise if shorter.
        peak = max(dT1, dT2, dT3)
        scaled = peak * (NOLOAD_RISE_WINDOW_S / max(duration_s, 1.0))
        if duration_s < NOLOAD_RISE_WINDOW_S:
            # D-175 (R8): the band is defined over 5 min. Motor #1's 23.7 s run
            # (peak ΔT 0.5 °C = 2 thermocouple LSBs) was scaled ×12.7 to
            # "6.3 °C, healthy". A short run is reported as measured, not judged.
            verdicts.append(
                f"No-load run {duration_s:.0f} s: measured peak ΔT {peak:+.2f} °C. NOT judged — "
                f"the {NOLOAD_RISE_MIN_C:.0f}–{NOLOAD_RISE_MAX_C:.0f} °C band is defined over "
                f"{NOLOAD_RISE_WINDOW_S / 60:.0f} min and a short run is not scaled up.")
        elif scaled < NOLOAD_RISE_MIN_C:
            verdicts.append(
                f"No-load rise (scaled to 5 min) {scaled:.1f} °C is BELOW "
                f"the healthy band {NOLOAD_RISE_MIN_C:.0f}–{NOLOAD_RISE_MAX_C:.0f} °C "
                f"— suspiciously little friction (broken bearings? open circuit?)")
        elif scaled > NOLOAD_RISE_MAX_C:
            verdicts.append(
                f"No-load rise (scaled to 5 min) {scaled:.1f} °C is ABOVE "
                f"the healthy band {NOLOAD_RISE_MIN_C:.0f}–{NOLOAD_RISE_MAX_C:.0f} °C "
                f"— mechanical drag (bearings), shorted turns, or a stuck "
                f"centrifugal switch leaving the start cap connected.")
        else:
            verdicts.append(
                f"No-load rise (scaled to 5 min) {scaled:.1f} °C is within "
                f"the healthy band {NOLOAD_RISE_MIN_C:.0f}–{NOLOAD_RISE_MAX_C:.0f} °C.")
    elif test_kind == "operational":
        peak_slope = max(s1, s2, s3)
        if not duration_s > 0:
            # D-185: no elapsed time → no rate. NaN fails every comparison and
            # fell through to "within the healthy band". A stable motor over a
            # real window still logs 0.0 °C/min (ΔT = 0), as it should.
            verdicts.append("Rise rate NOT computable — no elapsed time in the window.")
        # Excessive-heating alert (D-41)
        elif peak_slope > EXCESSIVE_HEATING_ALERT_C_PER_MIN:
            verdicts.append(
                f"Rise rate {peak_slope:.2f} °C/min EXCEEDS excessive-heating "
                f"alert threshold {EXCESSIVE_HEATING_ALERT_C_PER_MIN} °C/min "
                f"— check whether the rotor is stalled or the motor is under "
                f"a much heavier mechanical load than the healthy baseline.")
        elif peak_slope > OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN:
            verdicts.append(
                f"Rise rate {peak_slope:.2f} °C/min is above the healthy "
                f"early-stage band ({OPRUN_INITIAL_SLOPE_MIN_C_PER_MIN}–"
                f"{OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN} °C/min) — trending "
                f"towards excess losses.")
        elif peak_slope < OPRUN_INITIAL_SLOPE_MIN_C_PER_MIN:
            verdicts.append(
                f"Rise rate {peak_slope:.2f} °C/min is below the healthy "
                f"early-stage band ({OPRUN_INITIAL_SLOPE_MIN_C_PER_MIN}–"
                f"{OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN} °C/min) — either not "
                f"loaded, or extrapolates to a very low equilibrium.")
        else:
            verdicts.append(
                f"Rise rate {peak_slope:.2f} °C/min is within the healthy "
                f"early-stage band ({OPRUN_INITIAL_SLOPE_MIN_C_PER_MIN}–"
                f"{OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN} °C/min).")
            # D-182: no equilibrium extrapolation. A straight line from the
            # first minutes (motor #1: 4 min → "168.7 °C at 90 min") ignores the
            # exponential approach to equilibrium; no motor standard allows
            # projecting a short heat run (IEC 60034-1 §8.7.1, IEEE 112 §5.9.4,
            # IEEE 114 §10.3 all run to equilibrium — research D-180).
            verdicts.append(
                f"Equilibrium rise NOT projected — a {duration_s / 60:.0f}-min run is too short "
                "(needs ≈ 1 thermal time constant, D-180).")

    return HeatingReport(
        test_kind=test_kind,
        duration_s=round(duration_s, 2),
        tamb_start_c=None if TAMB_start is None else round(TAMB_start, 2),
        tamb_end_c=None if TAMB_end is None else round(TAMB_end, 2),
        dT_t_fan_c=round(dT1, 2),
        dT_t_shaft_c=round(dT2, 2),
        dT_t_cable_c=round(dT3, 2),
        slope_t_fan_c_per_min=round(s1, 3),
        slope_t_shaft_c_per_min=round(s2, 3),
        slope_t_cable_c_per_min=round(s3, 3),
        verdicts=verdicts,
        reference={
            "tc_locations":  TC_LOCATIONS,
            "noload_rise_band_c":      [NOLOAD_RISE_MIN_C, NOLOAD_RISE_MAX_C],
            "noload_window_s":         NOLOAD_RISE_WINDOW_S,
            "oprun_slope_band_c_per_min": [
                OPRUN_INITIAL_SLOPE_MIN_C_PER_MIN,
                OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN,
            ],
            "oprun_rise_at_equil_c":   [OPRUN_RISE_EQUIL_MIN_C,
                                          OPRUN_RISE_EQUIL_MAX_C],
            "oprun_time_to_equil_s":   [OPRUN_TIME_TO_EQUIL_MIN_S,
                                          OPRUN_TIME_TO_EQUIL_MAX_S],
            # Field name kept for backward-compat of any historical
            # heating_*.json readers; value now comes from renamed constant.
            "excessive_heating_rate_c_per_min": EXCESSIVE_HEATING_ALERT_C_PER_MIN,
            "excessive_heating_alert_c_per_min": EXCESSIVE_HEATING_ALERT_C_PER_MIN,
            "sources_note": (
                "HONESTY NOTE (D-30 audit): The specific numeric bands above "
                "are ORDER-OF-MAGNITUDE picks from workshop experience with "
                "the first tested motor. Previously this field claimed sources "
                "'IEC 60034-1 §8, Fitzgerald ch 6, EASA rewind guidelines' — "
                "that claim was fabricated. None of the specific numbers were "
                "quoted verbatim from those documents. Treat this heating "
                "report as ADVISORY, not authoritative, until validated "
                "against a fleet of tested motors or against a verified "
                "primary source. Only the 120 °C hard alarm in _t_note() is "
                "primary-sourced (IEC 60034-1 Class F ceiling 155 °C minus "
                "35 °C hot-spot margin — see config.py TYPICAL_HOT_WINDING_C)."
            ),
        },
    )
