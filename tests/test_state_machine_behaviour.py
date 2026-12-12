"""D-113 Block 4: state machine behavioural tests. Prior state: 19 survivors.
Focuses on _std helper, NoloadSteadyDetector, and TestEngine transitions.
"""
from __future__ import annotations

import math
from unittest.mock import MagicMock

import pytest

from app.state_machine import (
    NoloadSteadyDetector,
    Step,
    TestEngine,
    _std,
)
from app.thermal_gate import ThermalGate


class TestStd:
    def test_empty_returns_zero(self):
        assert _std([]) == 0.0

    def test_single_returns_zero(self):
        """Sample std needs n>=2."""
        assert _std([5.0]) == 0.0

    def test_two_identical_values(self):
        assert _std([3.0, 3.0]) == 0.0

    def test_two_different_values_bessel_correction(self):
        """Sample std (n-1 in denom) of [1, 3] = sqrt((1+1)/(2-1)) = √2."""
        assert math.isclose(_std([1.0, 3.0]), math.sqrt(2.0))

    def test_matches_hand_calculation(self):
        """_std([2, 4, 4, 4, 5, 5, 7, 9]) = sqrt(sum((xi-5)²)/7) = sqrt(32/7)."""
        expected = math.sqrt(32.0 / 7.0)
        assert math.isclose(_std([2, 4, 4, 4, 5, 5, 7, 9]), expected,
                            abs_tol=1e-9)

    def test_positive_when_dispersion_exists(self):
        assert _std([1.0, 2.0, 3.0]) > 0


class TestNoloadSteadyDetector:
    def test_not_steady_before_min_samples(self):
        """Needs ≥ 8 samples per code comment."""
        d = NoloadSteadyDetector(i_std_max=0.1)
        # Feed only 7 samples — feed API is (timestamp, I)
        for i in range(7):
            d._buf.append((float(i), 3.0))
        assert d.is_steady() is False

    def test_steady_when_i_stable(self):
        """8 identical samples within tolerance → steady=True."""
        d = NoloadSteadyDetector(i_std_max=0.1)
        for i in range(10):
            d._buf.append((float(i), 3.0))
        assert d.is_steady() is True

    def test_not_steady_when_i_noisy(self):
        """8 noisy samples with std > i_std_max → steady=False."""
        d = NoloadSteadyDetector(i_std_max=0.05)
        vals = [3.0, 5.0, 3.0, 5.0, 3.0, 5.0, 3.0, 5.0]
        for i, v in enumerate(vals):
            d._buf.append((float(i), v))
        assert d.is_steady() is False


class TestTestEngineTransitions:
    def _engine(self, **kw):
        return TestEngine(thermal=ThermalGate(), **kw)

    def test_initial_step_is_nameplate(self):
        e = self._engine()
        assert e.step == Step.NAMEPLATE

    def test_on_state_change_fires(self):
        cb = MagicMock()
        e = self._engine(on_state_change=cb)
        e._goto(Step.COLD_RESISTANCE)
        cb.assert_called_with(Step.COLD_RESISTANCE)
        assert e.step == Step.COLD_RESISTANCE

    def test_skip_pi_sets_flag_and_moves(self):
        e = self._engine()
        e.step = Step.COLD_PI
        e.skip_pi()
        assert e.step != Step.COLD_PI

    def test_start_pump_records_energised_time_and_fires_callback(self):
        cb = MagicMock()
        e = self._engine(on_energise=cb)
        e.start_pump()
        assert e._energised_at is not None
        cb.assert_called_once()
        assert e._deadhead_start is None

    def test_stop_pump_clears_time_and_fires_deenergise(self):
        cbe = MagicMock(); cbd = MagicMock()
        e = self._engine(on_energise=cbe, on_de_energise=cbd)
        e.start_pump()
        e.stop_pump()
        assert e._energised_at is None
        assert e._deadhead_start is None
        cbd.assert_called_once()
        assert e.step == Step.HOT_SUB_B_EFFICIENCY

    def test_deadhead_valve_closed_then_open(self):
        e = self._engine()
        e.start_pump()
        e.note_valve_closed()
        assert e._deadhead_start is not None
        e.note_valve_open()
        assert e._deadhead_start is None
        assert e.deadhead_elapsed_s() == 0.0

    def test_check_no_motor_false_before_energise(self):
        e = self._engine()
        assert e.check_no_motor(0.0) is False

    def test_check_no_motor_false_when_current_present(self):
        e = self._engine()
        e.start_pump()
        # Even at 0s, but with real current, returns False (no motor missing)
        assert e.check_no_motor(i_a=5.0) is False
