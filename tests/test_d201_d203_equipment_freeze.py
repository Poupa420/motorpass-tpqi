"""D-201: no tachometer exists, so the protocol has no tachometer step and a
motor with every other step done is FINAL. D-203: when the operator's
R_nominal is the R_meas reading, the D-32 class lookup is the independent
reference (one owner: tpqi.resolve_r_nominal), in the engine and the replay."""
import json

from app.protocol import PROTOCOL, band_status
from app.state_machine import TestEngine
from app.storage import MotorFolder, MotorId
from app.thermal_gate import ThermalGate
from app.tpqi import r_nominal_empirical, resolve_r_nominal
from app.tpqi_v2 import compute_tpqi_v2

DONE = {"nameplate.json": "{}", "inspection.json": "{}", "expert_grade.json": "{}",
        "raw_resistance.json": "{}", "raw_coldstart.csv": "t", "pi_test.json": "{}",
        "raw_noload.csv": "t", "raw_operational.csv": "t", "cycling_test.json": "{}",
        "installation_test.json": "{}", "summary.json": "{}"}


def test_protocol_has_no_tachometer_step(tmp_path):
    assert "tacho" not in {s.key for s in PROTOCOL}
    mf = MotorFolder(tmp_path, MotorId.parse("14112026#1"))
    for n, txt in DONE.items():
        (mf.base / n).write_text(txt)
    assert band_status(mf, has_pump=False).startswith("FINAL")


def test_v2_speed_gate_says_no_tachometer_not_a_missing_step():
    r = compute_tpqi_v2(ir_1min_mohm=2000.0, n0_rpm=None, p_rated_kw=1.5, i_rated_a=10.0,
                        speed_rpm=2890.0, f_rated_hz=50.0, r_cold_ohm=2.2, r_cold_temp_c=35.0,
                        p_cfw_w=240.0, u_p_cfw_w=5.0, v_noload_v=230.0, t_op_c=45.0, reference=None)
    assert "speed" not in r.gates                       # D-208: retired (R12)
    assert any("no speed sensor" in x for x in r.reasons)


def test_same_reading_resolves_to_the_d32_lookup():
    r, src = resolve_r_nominal(2.2, 2.2, 1.5)
    assert r == r_nominal_empirical(1.5) == 1.75 and "D-32" in src and "D-190" in src


def test_independent_operator_value_is_kept():
    assert resolve_r_nominal(2.2, 2.85, 0.74) == (2.85, "operator / nameplate")


def test_engine_scores_against_the_lookup_when_same_reading():
    e = TestEngine(ThermalGate())
    e.nameplate_complete(i_fl_a=10.0, r_nominal_ohm=2.2, has_pump=False, p_rated_kw=1.5)
    e.ctx.r_meas_ohm = 2.2
    e.ctx.i_nl_a = 8.93
    e.ctx.pf_steady_state = 0.20
    e._recompute_tpqi()
    t = e.ctx.tpqi
    assert t.inputs["R_nominal_ohm"] == 1.75 and t.inputs["R_nominal_independent"] is True
    assert "D-32" in t.inputs["R_nominal_source"]
    assert t.s_ra < 100.0                      # no longer 100 by construction


def test_replay_uses_the_same_owner(tmp_path):
    from app.historical_replay import replay_motor
    d = tmp_path / "data" / "24102026#9"
    d.mkdir(parents=True)
    (d / "nameplate.json").write_text(json.dumps({"p_rated_kw": 1.5, "i_rated_a": 10.0, "r_nominal_ohm": 2.2}))
    (d / "raw_resistance.json").write_text(json.dumps({"R_meas_ohm": 2.2}))
    (d / "raw_coldstart.csv").write_text("t_s,V,I,P,PF\n" + "".join(
        f"{t/5:.1f},230,8.9,420,0.20\n" for t in range(0, 60)))
    (d / "raw_noload.csv").write_text("t_s,V,I,P,PF,T_fan,T_shaft,T_cable,state\n" + "".join(
        f"{t/5:.1f},230,8.93,414,0.20,40,40,40,steady\n" for t in range(0, 400)))
    res = replay_motor(d, write=False)
    assert res.ok, res.reason
    assert res.new_tpqi["inputs"]["R_nominal_ohm"] == 1.75 and "D-32" in res.new_tpqi["inputs"]["R_nominal_source"]
