import time
from app.thermal_gate import ThermalGate


class TestGate:
    def test_defaults_block_before_any_data(self):
        g = ThermalGate()
        ok, _ = g.can_start_cold()
        assert ok is False   # no operator confirmation yet

    def test_hot_motor_blocked(self):
        g = ThermalGate()
        g.feed_temps(100.0, 100.0, 100.0, 25.0)   # 75 °C over ambient
        g.confirm_operator_ok()
        # Even with plenty of rest, sensor gate should refuse
        g._last_energised = time.monotonic() - 10000
        ok, why = g.can_start_cold()
        assert ok is False
        assert "housing" in why.lower()

    def test_cold_motor_but_no_rest(self):
        g = ThermalGate(min_rest_min=15)
        g.feed_temps(25.5, 25.5, 25.5, 25.0)   # 0.5 °C over ambient
        g.confirm_operator_ok()
        g.note_de_energised()          # just switched off — no rest
        ok, why = g.can_start_cold()
        assert ok is False
        assert "rest" in why.lower()

    def test_all_gates_open(self):
        g = ThermalGate(min_rest_min=0.0)      # rest not required
        g.feed_temps(26.0, 26.0, 26.0, 25.0)
        g.confirm_operator_ok()
        # simulate motor that's been off long enough
        g._last_energised = time.monotonic() - 1
        ok, why = g.can_start_cold()
        assert ok is True

    def test_pause_invalidates_operator_confirm(self):
        g = ThermalGate(min_rest_min=0.0)
        g.feed_temps(26.0, 26.0, 26.0, 25.0)
        g.confirm_operator_ok()
        g._last_energised = time.monotonic() - 1
        assert g.can_start_cold()[0]
        g.force_recheck_after_pause()
        assert g.can_start_cold()[0] is False
