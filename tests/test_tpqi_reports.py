"""D-232: report numbers re-derived from raw data must match the independent 2 Dec audit."""
import pytest

from tpqi_reports import analysis as A

pytestmark = pytest.mark.skipif(not (A.ROOT / "raw" / f"{A.DAY}_pzem.csv").exists(), reason="TPQI_Data not on this PC")


def test_saturation_exponent_motor1():
    vs = A.variac_steps()
    assert len(vs["points"]) == 5
    assert vs["exponent_n"] == pytest.approx(4.9, abs=0.15)


@pytest.mark.parametrize("m,share", [("24102026#1", 0.44), ("24102026#2", 0.79), ("24102026#3", 0.43)])
def test_em_share_matches_audit(m, share):
    assert A.vib_run(m)["em_share"] == pytest.approx(share, abs=0.01)


def test_missing_is_none_never_zero():
    f = A.motor_features("24102026#2")
    assert f["sat_exponent"]["value"] is None and f["sat_exponent"]["note"]
    assert all(v["value"] != 0 for v in f.values())


def test_variac_sweep_not_pooled_into_steady_runs():
    r = A.runs(A.DAY)
    assert (r.kind == "variac sweep").sum() == 1
    assert r[r.kind == "steady"].V_span.max() < 10


def test_windows_from_session_logs_for_other_days(tmp_path):
    d = tmp_path / "data" / "05122026#1"
    d.mkdir(parents=True)
    (d / "session_log.txt").write_text("[2026-12-05T09:10:00+03:00] Session opened\n")
    e = tmp_path / "data" / "05122026#2"
    e.mkdir()
    (e / "session_log.txt").write_text("[2026-12-05T11:00:00+03:00] Session opened\n")
    w = A.windows("20261205", tmp_path)
    assert w == {"05122026#1": ("09:10", "11:00"), "05122026#2": ("11:00", "23:59")}


def test_motor_report_with_card_comparison(tmp_path):
    """PDF section 5 renders a card comparison (test-only card: the same real session appended twice)."""
    import copy

    from tpqi_cards import card as C
    from tpqi_cards.from_session import card_from_folder
    from tpqi_reports import motor_report

    c = card_from_folder(A.ROOT / "data" / "24102026#3")
    s2 = copy.deepcopy(c["sessions"][0])
    for k in ("hash", "prev_hash", "comparison", "signature"):
        s2.pop(k, None)
    s2["uuid"] = "test-only"
    c = C.append_session(c, s2)
    assert c["sessions"][1]["comparison"]["overall"] == "CONSISTENT"
    p = motor_report("24102026#3", tmp_path, c)
    assert p.exists() and p.stat().st_size > 50_000
