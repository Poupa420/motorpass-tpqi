"""D-144: a PI that cannot be measured is None, not a number (R3).

Both readings at the meter's over-range ceiling gave PI = 2000/2000 = 1.0,
stored as a measured ratio; a grounded winding (0 MΩ) stored PI = 0.0.
"""
import json

from app.pi_test import compute_pi


def test_over_range_pi_is_not_a_measurement():
    r = compute_pi(2000.0, 2000.0)
    assert r.pi is None and r.band == "OVER_RANGE"


def test_grounded_winding_pi_is_undefined():
    r = compute_pi(0.0, 0.0)
    assert r.pi is None and r.band == "FAILED"


def test_normal_pi_unchanged():                     # EQ-05 path
    assert compute_pi(50.0, 200.0).pi == 4.0


def test_resume_restores_an_over_range_pi(qapp, tmp_path):
    from app.corrections import CtCalibration
    from app.storage import MotorFolder, MotorId, Nameplate
    from app.ui.test_screen import TestScreen
    mf = MotorFolder(tmp_path, MotorId.parse("24102026#3"))
    (mf.base / "raw_resistance.json").write_text(json.dumps({"R_meas_ohm": 2.0}))
    (mf.base / "raw_coldstart.csv").write_text("t_s,V,I,P,PF,T_fan,T_shaft,T_cable\n0.0,230,0,0,1,25,25,25\n")
    (mf.base / "pi_test.json").write_text(json.dumps(compute_pi(2000.0, 2000.0).as_dict()))
    ts = TestScreen(mf, Nameplate.from_dict({}), CtCalibration(), resuming=True)
    assert ts.engine.ctx.pi_result is not None and ts.engine.ctx.pi_result.pi is None
