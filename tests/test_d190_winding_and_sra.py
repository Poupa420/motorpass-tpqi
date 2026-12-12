"""D-190 (F5): which winding R was measured on is recorded, and S_Ra = 100
that comes only from R_nominal being the same reading is flagged."""
from PyQt6.QtWidgets import QInputDialog

from app.tpqi import compute_tpqi
from tests.test_d136_energise_state import _screen


def test_identical_r_nominal_is_flagged():
    t = compute_tpqi(2.2, 2.2, 3.5, 10.0, 0.22)
    assert t.inputs["R_nominal_independent"] is False and "by construction" in t.inputs["S_Ra_note"]
    assert t.s_ra == 100.0                                   # score itself unchanged


def test_independent_r_nominal_not_flagged():
    t = compute_tpqi(2.25, 2.2, 3.5, 10.0, 0.22)
    assert t.inputs["R_nominal_independent"] is True and "S_Ra_note" not in t.inputs


def test_winding_recorded(qapp, tmp_path, monkeypatch):
    import json
    ts, _ = _screen(tmp_path, monkeypatch)
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(lambda *a, **k: ("main (run) winding", True)))
    ts._commit_resistance(2.2, source="multimeter")
    d = json.loads((ts.mf.base / "raw_resistance.json").read_text())
    assert d["winding"] == "main (run) winding"
