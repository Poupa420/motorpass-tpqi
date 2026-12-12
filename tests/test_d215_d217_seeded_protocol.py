"""D-215 seeded-fault arithmetic; D-217 protocol steps for new motors only."""
from types import SimpleNamespace

from app.loss_budget import seeded_fault_check
from app.protocol import step_report
from app.storage import MotorId


def test_seeded_fault_passes_when_rise_equals_i2_dr():
    r = seeded_fault_check(p0_w=224.0, v0_v=226.0, i0_a=1.92, p1_w=224.0 + 1.9**2 * 3.0 - 1.0,
                           v1_v=226.0, i1_a=1.9, pf1=0.52, delta_r_ohm=3.0, rotational_w=200.0)
    assert r["verdict"].startswith("PASS") and r["signal_to_u"] > 1


def test_seeded_fault_fails_when_rise_is_absent():
    r = seeded_fault_check(p0_w=224.0, v0_v=226.0, i0_a=1.92, p1_w=224.0, v1_v=226.0, i1_a=1.9,
                           pf1=0.52, delta_r_ohm=6.0, rotational_w=50.0)
    assert r["verdict"].startswith("FAIL")


def _mf(tmp_path, mid):
    return SimpleNamespace(base=tmp_path, mid=MotorId.parse(mid))


def test_new_steps_required_only_for_new_motors(tmp_path):
    old = step_report(_mf(tmp_path, "24102026#1"), has_pump=False)
    new = step_report(_mf(tmp_path, "20112026#1"), has_pump=False)
    assert "noload_sweep" not in old and "coastdown" not in old
    assert new["noload_sweep"]["state"] == "missing" and new["coastdown"]["state"] == "missing"
