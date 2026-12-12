"""D-186 (F1): the stuck-centrifugal-switch veto comes from the motor's
topology (inspection), not from has_pump. Since D-182 has_pump=False means
'tested uncoupled'; all three 2026-10-24 motors are cap-start but the old
D-39 'pump-less ⇒ PSC' veto ruled the switch out on every one."""
import json

from app.diagnostics import (
    DiagnosticPrimitives,
    build_primitives,
    compute_diagnostics_from_primitives,
)


def _prim(**kw):
    base = dict(i_nl_over_i_fl=0.893, pf_steady_state=0.2, r_ratio=1.0, pi_band="INTACT",
                hand_spin="slight_drag", bearing_sound="quiet", radial_play="no", axial_play="no",
                has_pump=False, switch_caps_freshly_serviced="unknown", is_noload_only=False)
    base.update(kw)
    return DiagnosticPrimitives(**base)


def _ids(p):
    return [h.fault_id for h in compute_diagnostics_from_primitives(p).ranked]


def test_cap_start_uncoupled_motor_can_have_a_stuck_switch():
    assert "stuck_centrifugal_switch" in _ids(_prim(has_centrifugal_switch=True))


def test_psc_motor_has_no_switch_to_stick():
    assert "stuck_centrifugal_switch" not in _ids(_prim(has_centrifugal_switch=False))


def test_topology_read_from_inspection(tmp_path):
    from app.state_machine import MotorContext
    from app.storage import MotorFolder, MotorId, Nameplate
    mf = MotorFolder(tmp_path, MotorId.parse("24102026#9"))
    (mf.base / "inspection.json").write_text(json.dumps({"answers": {"topology": "cap_start"}}))
    p = build_primitives(MotorContext(), mf, Nameplate.from_dict({"i_rated_a": 10.0}))
    assert p.has_centrifugal_switch is True
