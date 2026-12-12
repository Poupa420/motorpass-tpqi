"""D-178: pump pressure is tested off the rig (Pump Test dialog: bar + A).
A motor with a pump still goes installation → DONE, never into a live pump step."""
from app.state_machine import Step, TestEngine
from app.thermal_gate import ThermalGate


def test_pump_motor_skips_live_pump_step():
    for finish in ("record", "skip"):
        e = TestEngine(ThermalGate())
        e.ctx.has_pump = True
        e.step = Step.HOT_INSTALLATION
        e.record_installation(object()) if finish == "record" else e.skip_installation()
        assert e.step == Step.DONE
