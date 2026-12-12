"""D-131 / D-132: the calibration store never loses or chokes on a file."""
import json

from app.calibration import CalibrationStore
from app.corrections import CtCalibration


def test_two_saves_in_the_same_minute_both_survive(tmp_path):     # D-131
    st = CalibrationStore(tmp_path)
    p1 = st.save_ct(CtCalibration(a=1.01, unit_label="U1"))
    p2 = st.save_ct(CtCalibration(a=1.02, unit_label="U1"))
    assert p1 != p2 and p1.exists() and p2.exists()
    assert json.loads(p1.read_text())["a"] == 1.01
    latest = st.latest_ct()
    assert latest is not None and latest.a == 1.02                 # newest wins


def test_corrupt_latest_file_is_refused_not_a_crash(tmp_path):     # D-132
    st = CalibrationStore(tmp_path)
    st.save_ct(CtCalibration(a=1.01, unit_label="U1"))
    (st.dir / "ct_29991231_235959.json").write_text('{"n_loops": 1, "a": ')   # half-written
    assert st.latest_ct() is None          # never silently falls back to an older (other-unit) file
