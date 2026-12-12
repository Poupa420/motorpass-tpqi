"""D-113 Item 1: contract-vs-hardware regression suite.

Prior state: Block 5 added isfinite() preconditions across six physics
modules. Real hardware (thermocouple disconnect, DHT death, PZEM
Modbus-dead, MPU rail) DOES produce NaN on live streams — D-41 preserves
those NaNs as literal, per R3. A contract that crashes the app mid-test
at the bench is worse than the NaN it was meant to catch.

This suite proves every hardware-reachable function survives the
hardware failure modes we've directly observed:
  - Motor #4 (D-94): PZEM dead → NaN V/I/P/PF/HZ
  - 2026-09-16 rig spiral: MPU railed at ±2.0000 g exactly
  - D-41: thermocouple disconnected → NaN T_fan/T_shaft/T_cable
  - DHT22 dead: NaN TAMB

Each test IS a regression: the pre-fix version raised ViolationError;
the post-fix version returns NaN or a controlled INSUFFICIENT_DATA
result. Any future change that reintroduces the crash is caught here.
"""
from __future__ import annotations

import math

import numpy as np
import pytest


# ─────────────────────────────────────────────────────────────────────────────
# r_hot — thermocouple NaN survives
# ─────────────────────────────────────────────────────────────────────────────
class TestRHotWithNaN:
    def test_nan_t_hot_returns_nan(self):
        """Disconnected thermocouple (D-41) — NaN T_hot must not crash."""
        from app.power_analysis import r_hot
        result = r_hot(r_cold_ohm=2.0, t_hot_c=float("nan"), t_ref_c=25.0)
        assert math.isnan(result)

    def test_nan_t_ref_returns_nan(self):
        """DHT22 dead → TAMB=NaN → passed as t_ref."""
        from app.power_analysis import r_hot
        result = r_hot(r_cold_ohm=2.0, t_hot_c=75.0, t_ref_c=float("nan"))
        assert math.isnan(result)

    def test_nan_r_cold_still_raises(self):
        """R_cold comes from operator megohmmeter; NaN there IS a bug."""
        from app.power_analysis import r_hot
        with pytest.raises((ValueError, AssertionError)):
            r_hot(r_cold_ohm=float("nan"), t_hot_c=75.0, t_ref_c=25.0)

    def test_valid_inputs_still_work(self):
        from app.power_analysis import r_hot
        assert r_hot(2.0, 75.0, 25.0) > 2.0


# ─────────────────────────────────────────────────────────────────────────────
# compute_tpqi — hardware-NaN → INSUFFICIENT_DATA (never crash)
# ─────────────────────────────────────────────────────────────────────────────
class TestComputeTpqiWithNaN:
    def test_nan_r_meas_returns_insufficient(self):
        """Resistance test failed → NaN R_meas → controlled result."""
        from app.tpqi import compute_tpqi
        r = compute_tpqi(float("nan"), 8.0, 1.5, 6.0, 0.85)
        assert r.band == "INSUFFICIENT_DATA"
        assert math.isnan(r.tpqi)

    def test_nan_pf_returns_insufficient(self):
        """PZEM dead → NaN PF → controlled result."""
        from app.tpqi import compute_tpqi
        r = compute_tpqi(8.0, 8.0, 1.5, 6.0, float("nan"))
        assert r.band == "INSUFFICIENT_DATA"
        assert "reason" in r.inputs

    def test_nan_i_nl_returns_insufficient(self):
        from app.tpqi import compute_tpqi
        r = compute_tpqi(8.0, 8.0, float("nan"), 6.0, 0.85)
        assert r.band == "INSUFFICIENT_DATA"

    def test_r_nominal_nan_still_raises(self):
        """R_nominal is operator/lookup; NaN there is a real bug upstream."""
        from app.tpqi import compute_tpqi
        with pytest.raises((ValueError, AssertionError)):
            compute_tpqi(8.0, float("nan"), 1.5, 6.0, 0.85)

    def test_i_fl_nan_still_raises(self):
        """I_FL is nameplate; NaN there is a real bug."""
        from app.tpqi import compute_tpqi
        with pytest.raises((ValueError, AssertionError)):
            compute_tpqi(8.0, 8.0, 1.5, float("nan"), 0.85)


# ─────────────────────────────────────────────────────────────────────────────
# score_pf / score_ic / score_ra — sensor NaN → NaN score
# ─────────────────────────────────────────────────────────────────────────────
class TestSubScoresWithNaN:
    def test_score_pf_nan_returns_nan(self):
        from app.tpqi import score_pf
        assert math.isnan(score_pf(float("nan")))

    def test_score_ic_nan_i_nl_returns_nan(self):
        from app.tpqi import score_ic
        assert math.isnan(score_ic(float("nan"), 6.0))

    def test_score_ra_nan_r_meas_returns_nan(self):
        from app.tpqi import score_ra
        assert math.isnan(score_ra(float("nan"), 8.0))


# ─────────────────────────────────────────────────────────────────────────────
# u_pf_pzem / u_voltage_pzem / u_current_pzem — NaN → NaN
# ─────────────────────────────────────────────────────────────────────────────
class TestUncertaintyWithNaN:
    def test_u_pf_nan_returns_nan(self):
        from app.uncertainty import u_pf_pzem
        assert math.isnan(u_pf_pzem(float("nan")))

    def test_u_voltage_nan_returns_nan(self):
        from app.uncertainty import u_voltage_pzem
        assert math.isnan(u_voltage_pzem(float("nan")))

    def test_u_current_nan_returns_nan(self):
        from app.uncertainty import u_current_pzem
        assert math.isnan(u_current_pzem(float("nan")))


# ─────────────────────────────────────────────────────────────────────────────
# vibration_metrics — MPU rail + NaN array
# ─────────────────────────────────────────────────────────────────────────────
class TestVibrationMetricsWithHwFailure:
    def test_railed_constant_gives_zero_ac_rms(self):
        """MPU stuck at +2.0000 g rail (2026-09-16 spiral). AC RMS
        should be ~0 (all DC), never crash."""
        from app.vibration_metrics import compute_metrics
        railed = np.full(400, 2.0000)
        m = compute_metrics(railed, 100.0, dlpf_applied=False)
        assert m.broadband_rms_g == pytest.approx(0.0, abs=1e-6)

    def test_nan_array_gives_nan_rms(self):
        """All-NaN input propagates as NaN (no crash)."""
        from app.vibration_metrics import compute_metrics
        arr = np.full(400, float("nan"))
        m = compute_metrics(arr, 100.0, dlpf_applied=False)
        assert math.isnan(m.broadband_rms_g)

    def test_inf_fs_still_raises(self):
        """fs is a project constant, never live hardware."""
        from app.vibration_metrics import compute_metrics
        with pytest.raises((ValueError, AssertionError)):
            compute_metrics(np.zeros(100), float("inf"), dlpf_applied=False)


# ─────────────────────────────────────────────────────────────────────────────
# Real-data replay — every contracted function against motor #1's live CSV
# ─────────────────────────────────────────────────────────────────────────────
from pathlib import Path

REAL_DATA_ROOT = Path.home() / "Desktop/TPQI_Data/archive/pre_2026-10-24"
_motor_1 = REAL_DATA_ROOT / "24072026#1"

pytestmark_realdata = pytest.mark.skipif(
    not (_motor_1 / "raw_operational.csv").exists(),
    reason="motor #1 raw CSVs not present"
)


class TestContractsSurviveMotor1RawData:
    """Replay first 500 rows of motor #1's operational data through
    every contracted function. Must not raise on any row."""

    @pytestmark_realdata
    def test_r_hot_survives_500_rows(self):
        import csv

        from app.power_analysis import r_hot
        with (_motor_1 / "raw_operational.csv").open() as f:
            rd = csv.reader(f); next(rd)
            for i, row in enumerate(rd):
                if i > 500: break
                for T_col in (7, 8, 9, 10):   # T_fan, T_shaft, T_cable, TAMB
                    try: T = float(row[T_col])
                    except (ValueError, IndexError): continue
                    # Just verify no crash
                    _ = r_hot(2.0, T, 25.0)

    @pytestmark_realdata
    def test_uncertainty_functions_survive_500_rows(self):
        import csv

        from app.uncertainty import u_current_pzem, u_pf_pzem, u_voltage_pzem
        with (_motor_1 / "raw_operational.csv").open() as f:
            rd = csv.reader(f); next(rd)
            for i, row in enumerate(rd):
                if i > 500: break
                try:
                    V, I, PF = float(row[2]), float(row[3]), float(row[5])
                except (ValueError, IndexError): continue
                _ = u_voltage_pzem(V)
                _ = u_current_pzem(I)
                if 0 <= PF <= 1.05:
                    _ = u_pf_pzem(PF)

    @pytestmark_realdata
    def test_score_pf_survives_500_rows(self):
        import csv

        from app.tpqi import score_pf
        with (_motor_1 / "raw_operational.csv").open() as f:
            rd = csv.reader(f); next(rd)
            for i, row in enumerate(rd):
                if i > 500: break
                try: PF = float(row[5])
                except (ValueError, IndexError): continue
                if 0 <= PF <= 1.05:
                    _ = score_pf(PF)
