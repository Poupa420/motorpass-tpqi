"""D-230 (2026-12-02 audit): a run capacitor contradicts a 'cap_start' label."""
from app.loss_budget import topology_conflict


def test_cap_start_with_run_cap_is_flagged():
    assert "run capacitor of 13.7" in topology_conflict("cap_start", 13.7)


def test_consistent_labels_pass():
    assert topology_conflict("cap_start", None) is None
    assert topology_conflict("cap_start_cap_run", 37.7) is None
    assert topology_conflict("PSC", 20.0) is None
    assert topology_conflict(None, 20.0) is None
