"""D-195 (audit M5): the single capacitor field is the START cap on a cap-start
motor. #3 (cap_start) showed "Run capacitor µF drift −31 %" — a start-cap finding
labelled as a run-cap one. Storage keys stay (legacy); labels and provenance say
which capacitor it is."""
import json

from app.diagnostics import _FAULT_LIBRARY, build_primitives


def test_cap_fault_is_not_labelled_run_only():
    sig = next(s for s in _FAULT_LIBRARY if s.fault_id == "run_capacitor_drift")
    assert not sig.display_name.startswith("Run capacitor")


def test_cap_start_provenance_names_the_start_cap(tmp_path):
    from app.state_machine import MotorContext
    from app.storage import MotorFolder, MotorId, Nameplate
    mf = MotorFolder(tmp_path, MotorId.parse("24102026#9"))
    (mf.base / "inspection.json").write_text(json.dumps({"answers": {"topology": "cap_start"}}))
    np_ = Nameplate.from_dict({"i_rated_a": 10.0, "run_cap_uf": 20.0, "run_cap_uf_measured": 13.7})
    p = build_primitives(MotorContext(), mf, np_)
    assert p.cap_delta_run_pct == -31.5
    assert "START capacitor" in p.provenance["cap_delta_run_pct"]
