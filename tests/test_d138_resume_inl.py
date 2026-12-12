"""D-138: resuming a motor restores the I_NL that was captured, not a re-scaled one.

Resume took the CSV's (already calibrated) steady median and multiplied it by
the CURRENT calibration's slope "assuming capture used a = 1.0" — applying
the calibration twice for any folder captured with a calibration (all of
tomorrow's), or applying another PZEM unit's slope to old data.
"""
import json

import pytest

from app.corrections import CtCalibration
from app.storage import MotorFolder, MotorId, Nameplate

CAL = CtCalibration(n_loops=1, a=0.9, b=0.0, unit_label="PZEM-100A #2", pzem_a_is_raw=True,
                    clamp_position="single_conductor",
                    clamp_readings=[{"pzem_a": x, "clamp_a": 0.9 * x, "n_loops": 1} for x in (1, 3, 8)])
HDR = "t_s,V,I,P,PF,T_fan,T_shaft,T_cable,state\n"


def _folder(tmp_path, with_tpqi):
    mf = MotorFolder(tmp_path, MotorId.parse("24102026#4"))
    b = mf.base
    (b / "raw_resistance.json").write_text(json.dumps({"R_meas_ohm": 2.0}))
    (b / "raw_coldstart.csv").write_text("t_s,V,I,P,PF,T_fan,T_shaft,T_cable\n0.0,230,0,0,1,25,25,25\n")
    (b / "pi_test.json").write_text(json.dumps({"r_1min_mohm": 100.0, "r_10min_mohm": 200.0, "pi": 2.0,
                                                "band": "GOOD", "test_voltage_v": 1000, "verdict": "x",
                                                "dated": "2026-10-24T10:00:00+03:00"}))
    rows = [f"{0.2 * k},230,0.0,0,1.0,30,30,30,steady\n" for k in range(9)]           # pre-onset zeros
    rows += [f"{2 + 0.2 * k},230,3.0,200,0.3,30,30,30,steady\n" for k in range(30)]
    (b / "raw_noload.csv").write_text(HDR + "".join(rows))
    if with_tpqi:
        (b / "tpqi.json").write_text(json.dumps({"inputs": {"I_NL_A": 3.05}}))
    return mf


@pytest.mark.parametrize("with_tpqi,expected", [(True, 3.05), (False, 3.0)])
def test_resume_restores_captured_i_nl(qapp, tmp_path, with_tpqi, expected):
    from app.ui.test_screen import TestScreen
    ts = TestScreen(_folder(tmp_path, with_tpqi), Nameplate.from_dict({"i_rated_a": 10.0}), CAL, resuming=True)
    assert ts.engine.ctx.i_nl_a == pytest.approx(expected)
