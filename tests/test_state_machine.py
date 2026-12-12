from app.state_machine import TestEngine, Step, NoloadSteadyDetector
from app.thermal_gate import ThermalGate


class TestFlow:
    def _fresh(self):
        g = ThermalGate(min_rest_min=0.0)
        e = TestEngine(g)
        e.nameplate_complete(i_fl_a=8.0, r_nominal_ohm=10.0, has_pump=False)
        return e, g

    def test_starts_at_cold_r(self):
        e, _ = self._fresh()
        assert e.step == Step.COLD_RESISTANCE

    def test_resistance_advances(self):
        e, _ = self._fresh()
        e.resistance_captured(10.5)
        assert e.step == Step.COLD_PF
        assert e.ctx.r_meas_ohm == 10.5

    def test_cold_gate_blocks(self):
        e, g = self._fresh()
        e.resistance_captured(10.5)
        # Housing too hot → refuse
        g.feed_temps(100.0, 100.0, 100.0, 25.0)
        ok, _ = e.start_coldstart_pf()
        assert not ok

    def test_full_happy_path(self):
        e, g = self._fresh()
        g.feed_temps(25.5, 25.5, 25.5, 25.0)
        e.resistance_captured(10.0)
        g.confirm_operator_ok()
        ok, _ = e.start_coldstart_pf()
        assert ok
        # We can't cheaply rewind monotonic in a unit test; just verify the
        # state transitions work by stopping directly.
        e.stop_coldstart()
        assert e.step == Step.COLD_PI    # PI step is optional but always presented
        e.skip_pi()
        assert e.step == Step.HOT_NOLOAD

    def test_pi_recorded_advances(self):
        e, g = self._fresh()
        g.feed_temps(25.5, 25.5, 25.5, 25.0)
        e.resistance_captured(10.0)
        g.confirm_operator_ok()
        e.start_coldstart_pf()
        e.stop_coldstart()
        from app.pi_test import compute_pi
        pi = compute_pi(100.0, 300.0)
        e.record_pi(pi)
        assert e.step == Step.HOT_NOLOAD
        assert e.ctx.pi_result.pi == 3.0

    def test_sub_b_recorded_advances(self):
        e, g = self._fresh()
        # Force through to HOT_PUMP by jumping the state directly:
        e.ctx.has_pump = True
        e._goto(Step.HOT_PUMP)
        e.start_pump()
        e.stop_pump()
        assert e.step == Step.HOT_SUB_B_EFFICIENCY
        from app.sub_b_efficiency import compute_sub_b
        r = compute_sub_b(180, 6, 250, 2, 25.0)
        e.record_sub_b(r)
        assert e.step == Step.DONE
        assert e.ctx.sub_b_result.eff_combined > 0


class TestSteadyDetector:
    def test_starts_unsteady(self):
        d = NoloadSteadyDetector()
        d.feed(2.5); d.feed(2.6)
        assert not d.is_steady()

    def test_becomes_steady(self):
        d = NoloadSteadyDetector(window_s=1.0, i_std_max=0.5)
        for _ in range(20):
            d.feed(2.5)
        assert d.is_steady()
