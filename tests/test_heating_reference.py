"""D-113 Block 4: behavioural tests for heating_reference.compute_heating_report
and _slope. Prior state: 190 uncovered mutants across compute_heating_report
— this module gates every thermal verdict downstream.

User directive: real behavioural asserts, not coverage padding.
"""
from __future__ import annotations

import math

from app.config import (
    EXCESSIVE_HEATING_ALERT_C_PER_MIN,
    NOLOAD_RISE_MAX_C,
    NOLOAD_RISE_MIN_C,
    NOLOAD_RISE_WINDOW_S,
    OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN,
    OPRUN_INITIAL_SLOPE_MIN_C_PER_MIN,
)
from app.heating_reference import _slope, compute_heating_report


# ─────────────────────────────────────────────────────────────────────────────
# _slope — dT / duration_min
# ─────────────────────────────────────────────────────────────────────────────
class TestSlope:
    def test_zero_duration_logs_zero(self):
        """User decision (D-185): never NaN; the verdict flags the empty window."""
        assert _slope(dT_c=10.0, dur_s=0.0) == 0.0

    def test_negative_duration_logs_zero(self):
        """Guard: negative duration never divides."""
        assert _slope(dT_c=10.0, dur_s=-5.0) == 0.0

    def test_exact_slope_60s_10c(self):
        """60 s = 1 min. dT = 10 °C. Slope = 10 °C/min exactly."""
        assert _slope(dT_c=10.0, dur_s=60.0) == 10.0

    def test_slope_scales_linearly_with_dt(self):
        """dT doubled at same duration → slope doubled."""
        assert _slope(20.0, 120.0) == 2 * _slope(10.0, 120.0)

    def test_slope_inverse_with_duration(self):
        """Same dT, duration doubled → slope halved."""
        s1 = _slope(10.0, 60.0)
        s2 = _slope(10.0, 120.0)
        assert math.isclose(s2, s1 / 2)

    def test_negative_dT_returns_negative_slope(self):
        """Cooling → negative slope (motor was already hot when test started)."""
        assert _slope(-5.0, 60.0) == -5.0


# ─────────────────────────────────────────────────────────────────────────────
# compute_heating_report — noload path
# ─────────────────────────────────────────────────────────────────────────────
class TestNoLoadRise:
    def _mk(self, dT: float = 10.0, dur: float = 300.0):
        """Build inputs where each T_x_end = T_x_start + dT."""
        return compute_heating_report(
            test_kind="noload", duration_s=dur,
            T_fan_start=25.0,   T_fan_end=25.0 + dT,
            T_shaft_start=25.0, T_shaft_end=25.0 + dT,
            T_cable_start=25.0, T_cable_end=25.0 + dT,
            TAMB_start=25.0, TAMB_end=25.0)

    def test_dT_per_sensor_matches_input(self):
        r = self._mk(dT=15.0, dur=300.0)
        assert r.dT_t_fan_c   == 15.0
        assert r.dT_t_shaft_c == 15.0
        assert r.dT_t_cable_c == 15.0

    def test_slopes_computed_correctly(self):
        r = self._mk(dT=10.0, dur=120.0)   # 10 °C in 2 min → 5.0 °C/min
        for s in (r.slope_t_fan_c_per_min, r.slope_t_shaft_c_per_min,
                  r.slope_t_cable_c_per_min):
            assert math.isclose(s, 5.0)

    def test_scaled_rise_below_healthy_flags(self):
        """dT scaled to 5 min < NOLOAD_RISE_MIN_C → verdict says BELOW."""
        # Pick dT so that (dT * NOLOAD_RISE_WINDOW_S/dur) < NOLOAD_RISE_MIN_C
        low_dT = (NOLOAD_RISE_MIN_C - 1.0) * (300.0 / NOLOAD_RISE_WINDOW_S)
        r = self._mk(dT=low_dT, dur=300.0)
        assert any("BELOW" in v for v in r.verdicts), (
            "expected BELOW verdict, got:\n" + "\n".join(r.verdicts))

    def test_scaled_rise_above_healthy_flags(self):
        high_dT = (NOLOAD_RISE_MAX_C + 5.0) * (300.0 / NOLOAD_RISE_WINDOW_S)
        r = self._mk(dT=high_dT, dur=300.0)
        assert any("ABOVE" in v for v in r.verdicts), (
            "expected ABOVE verdict, got:\n" + "\n".join(r.verdicts))

    def test_scaled_rise_within_band_flags_healthy(self):
        # Pick dT so that scaled sits comfortably inside the band
        mid = (NOLOAD_RISE_MIN_C + NOLOAD_RISE_MAX_C) / 2.0
        dT = mid * (300.0 / NOLOAD_RISE_WINDOW_S)
        r = self._mk(dT=dT, dur=300.0)
        assert any("within" in v for v in r.verdicts)
        assert not any("BELOW" in v or "ABOVE" in v for v in r.verdicts)


# ─────────────────────────────────────────────────────────────────────────────
# compute_heating_report — operational path
# ─────────────────────────────────────────────────────────────────────────────
class TestOperationalRise:
    def test_stable_motor_logs_zero_and_zero_window_is_not_healthy(self):
        """D-185: ΔT = 0 over 4 min ⇒ 0.0 °C/min (stable, logged); a 0 s window
        must never read 'within the healthy band'."""
        r = compute_heating_report("operational", 240.0, 30, 30, 30, 30, 30, 30, 29.5, 29.5)
        assert r.slope_t_cable_c_per_min == 0.0
        z = compute_heating_report("operational", 0.0, 30, 31, 30, 31, 30, 31, 29.5, 29.5)
        assert not any("healthy" in v for v in z.verdicts) and "NOT computable" in z.verdicts[0]

    def test_short_run_is_never_projected_to_equilibrium(self):
        """D-182: motor #1's 4-min run was projected to 168.7 °C at 90 min."""
        r = compute_heating_report("operational", 240.0, 25.0, 32.5, 25.0, 32.5, 25.0, 32.5, 25.0, 25.0)
        text = " ".join(r.verdicts)
        assert "NOT projected" in text and "Extrapolated" not in text

    def _mk(self, dT: float = 30.0, dur: float = 300.0):
        return compute_heating_report(
            test_kind="operational", duration_s=dur,
            T_fan_start=25.0,   T_fan_end=25.0 + dT,
            T_shaft_start=25.0, T_shaft_end=25.0 + dT,
            T_cable_start=25.0, T_cable_end=25.0 + dT,
            TAMB_start=25.0, TAMB_end=25.0)

    def test_locked_rotor_alert_when_peak_exceeds_threshold(self):
        """Slope > EXCESSIVE_HEATING_ALERT_C_PER_MIN → LOCKED-ROTOR-style alert."""
        dur_s = 60.0   # 1 min → slope = dT
        dT = EXCESSIVE_HEATING_ALERT_C_PER_MIN * dur_s / 60.0 + 5.0
        r = self._mk(dT=dT, dur=dur_s)
        assert any("EXCEEDS" in v for v in r.verdicts), (
            "expected EXCEEDS verdict for locked-rotor alert; got:\n"
            + "\n".join(r.verdicts))

    def test_above_initial_band_flags(self):
        """Slope above OPRUN_INITIAL_SLOPE_MAX but below excessive."""
        dur_s = 60.0
        dT = (OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN + 0.5) * dur_s / 60.0
        r = self._mk(dT=dT, dur=dur_s)
        joined = "\n".join(r.verdicts)
        assert "above the healthy" in joined, joined

    def test_below_initial_band_flags(self):
        dur_s = 60.0
        dT = (OPRUN_INITIAL_SLOPE_MIN_C_PER_MIN - 0.2) * dur_s / 60.0
        r = self._mk(dT=dT, dur=dur_s)
        joined = "\n".join(r.verdicts)
        assert "below the healthy" in joined, joined

# ─────────────────────────────────────────────────────────────────────────────
# HeatingReport structural invariants
# ─────────────────────────────────────────────────────────────────────────────
class TestReportShape:
    def test_report_test_kind_persisted(self):
        r = compute_heating_report("noload", 300.0, 25.0, 30.0, 25.0, 30.0,
                                    25.0, 30.0, 25.0, 25.0)
        assert r.test_kind == "noload"

    def test_report_duration_persisted(self):
        r = compute_heating_report("noload", 480.0, 25.0, 30.0, 25.0, 30.0,
                                    25.0, 30.0, 25.0, 25.0)
        assert r.duration_s == 480.0

    def test_report_verdicts_non_empty(self):
        r = compute_heating_report("noload", 300.0, 25.0, 30.0, 25.0, 30.0,
                                    25.0, 30.0, 25.0, 25.0)
        assert len(r.verdicts) >= 1

    def test_report_reference_dict_present(self):
        r = compute_heating_report("noload", 300.0, 25.0, 30.0, 25.0, 30.0,
                                    25.0, 30.0, 25.0, 25.0)
        assert isinstance(r.reference, dict)
        assert len(r.reference) > 0

    def test_report_as_dict_round_trip(self):
        r = compute_heating_report("operational", 300.0, 25.0, 27.0, 25.0, 28.0,
                                    25.0, 26.0, 25.0, 25.0)
        d = r.as_dict()
        for k in ("test_kind", "duration_s", "dT_t_fan_c",
                  "slope_t_fan_c_per_min", "verdicts", "reference"):
            assert k in d, f"missing key {k}"

    def test_unknown_test_kind_gives_no_verdict(self):
        """Unknown test_kind → verdicts list stays empty (no crash, no
        false verdict). This is a real defensive test — the current
        implementation returns just the base slopes."""
        r = compute_heating_report("mystery", 300.0, 25.0, 30.0, 25.0, 30.0,
                                    25.0, 30.0, 25.0, 25.0)
        assert len(r.verdicts) == 0
