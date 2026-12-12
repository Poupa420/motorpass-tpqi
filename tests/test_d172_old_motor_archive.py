"""D-172: motors tested before 2026-10-24 (old firmware/code) are moved,
byte-for-byte verified, into archive/pre_2026-10-24/ — out of every TPQI,
score and fleet listing (they all read data/), never deleted (R7)."""
import json
from pathlib import Path

import pytest

from app.storage import find_all_motor_ids
from scripts.archive_old_motors import archive_old_motors


def _motor(base: Path, mid: str, payload: bytes = b"x") -> Path:
    d = base / "data" / mid
    (d / "raw").mkdir(parents=True)
    (d / "summary.json").write_text(json.dumps({"tpqi": {"tpqi": 50}}))
    (d / "raw" / "raw_noload.csv").write_bytes(payload)
    return d


def test_old_motors_leave_data_and_listings(tmp_path):
    _motor(tmp_path, "24072026#1", b"old1")
    _motor(tmp_path, "12092026#6", b"old6")
    _motor(tmp_path, "24102026#7", b"new")          # tested today: stays
    moved = archive_old_motors(tmp_path)
    assert sorted(moved) == ["12092026#6", "24072026#1"]
    assert find_all_motor_ids(tmp_path) == ["24102026#7"]
    arch = tmp_path / "archive" / "pre_2026-10-24"
    assert (arch / "24072026#1" / "raw" / "raw_noload.csv").read_bytes() == b"old1"
    man = json.loads((arch / "MANIFEST.json").read_text())
    assert set(man["motors"]) == {"24072026#1", "12092026#6"}
    assert all(len(h) == 64 for m in man["motors"].values() for h in m.values())
    assert (arch / "README.md").exists()


def test_rerun_is_noop_and_refuses_overwrite(tmp_path):
    _motor(tmp_path, "24072026#1")
    archive_old_motors(tmp_path)
    assert archive_old_motors(tmp_path) == []        # nothing left to move
    _motor(tmp_path, "24072026#1", b"different")      # same ID re-appears in data/
    with pytest.raises(FileExistsError):
        archive_old_motors(tmp_path)
    assert (tmp_path / "data" / "24072026#1").exists()   # untouched, not lost


def test_replay_keeps_previous_diff(tmp_path):
    from app.historical_replay import ReplayResult, _write_replay_diff_md
    r = ReplayResult(motor_id="24072026#1", dated="2026-10-24T00:00:00+03:00", ok=False, reason="x")
    (tmp_path / "replay_diff.md").write_text("OLD RESULT")
    _write_replay_diff_md(tmp_path, r)
    kept = [p for p in tmp_path.glob("replay_diff.*.md")]
    assert len(kept) == 1 and kept[0].read_text() == "OLD RESULT"
    assert "Replay diff" in (tmp_path / "replay_diff.md").read_text()
