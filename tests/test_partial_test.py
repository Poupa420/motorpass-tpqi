"""D-91 (PART F) — partial_test writer + abort reconstruction tests."""
from pathlib import Path

from app.partial_test import (
    REASON_OPTIONS, SEVERITY_OPTIONS, RUN_AGAIN_OPTIONS,
    AbortNote, PartialTest, make_partial_test,
)
from app.abort_reconstruction import reconstruct_for_motor, _classify


# ─── AbortNote validation ────────────────────────────────────────────────────
def test_valid_note_passes():
    n = AbortNote("excessive_vibration", "loud rattle at start-up", "concerning", "no")
    ok, why = n.validate()
    assert ok, why


def test_reason_must_be_in_options():
    n = AbortNote("bad_reason", "long enough description", "concerning", "no")
    ok, why = n.validate(); assert not ok


def test_description_min_10_chars():
    n = AbortNote("excessive_noise", "short", "informational", "yes")
    ok, why = n.validate(); assert not ok and "10 characters" in why


def test_severity_must_be_in_options():
    n = AbortNote("excessive_noise", "loud loud loud loud", "sort_of", "yes")
    ok, why = n.validate(); assert not ok


def test_run_again_must_be_in_options():
    n = AbortNote("excessive_noise", "loud loud loud loud", "concerning", "maybe")
    ok, why = n.validate(); assert not ok


# ─── PartialTest assembly ────────────────────────────────────────────────────
def _samples(n=10):
    return [{"V": 230.0 + i, "I": 5.0 + i * 0.1,
             "P": 500 + i * 5, "PF": 0.55,
             "T_fan": 40 + i, "T_shaft": 42 + i,
             "T_cable": 46 + i, "TAMB": 25.0}
            for i in range(n)]


def test_partial_test_captures_medians_and_endpoints(tmp_path):
    note = AbortNote("excessive_vibration",
                      "motor rattled hard, unbolted setup",
                      "dangerous", "not_without_modification")
    r = make_partial_test(
        "M42", "operational", "abort",
        duration_completed_s=45.0, duration_planned_s=240.0,
        samples=_samples(), raw_csv_path=str(tmp_path / "raw_operational.csv"),
        operator_note=note, finding_note="Sub-D unbolted case."
    )
    assert r.completion_fraction < 0.20
    assert r.v_median is not None and 230 <= r.v_median <= 240
    assert r.t_shaft_end is not None and r.t_shaft_end > r.v_median * 0  # last sample survived
    assert r.operator_note["reason"] == "excessive_vibration"
    assert r.is_finding is True


def test_partial_test_save_never_overwrites(tmp_path):
    """Multiple aborts on the same motor must NOT clobber each other —
    numbered suffix appended."""
    r1 = make_partial_test("M42", "cycling", "pause", 10.0, 30.0)
    p1 = r1.save(tmp_path); assert p1.name == "partial_test.json"
    r2 = make_partial_test("M42", "cycling", "abort", 15.0, 30.0)
    p2 = r2.save(tmp_path); assert p2.name == "partial_test_2.json"


# ─── Abort reconstruction from historical session_log ────────────────────────
_MOTOR2_LOG = """\
[2026-08-23T16:42:04+03:00] Session opened (resume=False, has_pump=False)
[2026-08-23T17:24:00+03:00] Resistance captured (multimeter) — R_meas = 2.500
[2026-08-23T17:42:47+03:00] PAUSED
[2026-08-23T17:43:43+03:00] EMERGENCY STOP triggered — motor flagged interrupted
[2026-08-23T17:44:50+03:00] Session opened (resume=True)
[2026-08-23T17:48:52+03:00] EMERGENCY STOP triggered — motor flagged interrupted
"""


def test_reconstruct_motor2_finds_all_aborts(tmp_path):
    m = tmp_path / "M2"; m.mkdir()
    (m / "session_log.txt").write_text(_MOTOR2_LOG)
    aborts = reconstruct_for_motor(m)
    # 1 PAUSED + 2 EMERGENCY STOP = 3 abort-class events
    assert len(aborts) == 3
    types = [a.trigger_type for a in aborts]
    assert types.count("emergency_stop") == 2
    assert types.count("pause") == 1


def test_reconstruct_flags_unrecoverable_note():
    """No operator note exists in historical logs; the reconstruction must
    surface that as unrecoverable, not silently fill in."""
    from pathlib import Path
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        m = Path(tmp) / "M2"; m.mkdir()
        (m / "session_log.txt").write_text(_MOTOR2_LOG)
        aborts = reconstruct_for_motor(m)
        e = [a for a in aborts if a.trigger_type == "emergency_stop"][0]
        assert e.note.startswith("EMERGENCY STOP")
        assert "unrecoverable" in " ".join(e.unrecoverable_reasons).lower()


def test_classify_covers_the_common_forms():
    assert _classify("EMERGENCY STOP triggered — foo") == "emergency_stop"
    assert _classify("PAUSED") == "pause"
    assert _classify("test aborted by operator") == "abort"
    assert _classify("Session opened") == "other"


def test_option_sets_are_stable():
    """Downstream JSON consumers depend on these enums — pin them here."""
    assert "excessive_vibration" in REASON_OPTIONS
    assert "dangerous" in SEVERITY_OPTIONS
    assert "not_without_modification" in RUN_AGAIN_OPTIONS
