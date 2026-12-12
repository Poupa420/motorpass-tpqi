"""PART N + D-94 — data-integrity tests."""
from __future__ import annotations

from pathlib import Path

from app.data_integrity import (
    GAP_THRESHOLD_S,
    STALE_RUN_MIN_LEN,
    IntegrityReport,
    session_continuity_report,
    write_integrity_md,
)


def _write_daily(daily_dir: Path, day_stamp: str, rows: list[list[str]]) -> Path:
    daily_dir.mkdir(parents=True, exist_ok=True)
    p = daily_dir / f"{day_stamp}.csv"
    with p.open("w") as f:
        f.write("kktc_time,millis,V,I_pzem,P,PF,HZ,T_fan,T_shaft,T_cable\n")
        for r in rows:
            f.write(",".join(r) + "\n")
    return p


def _write_session_log(motor_dir: Path, start_iso: str, end_iso: str) -> None:
    motor_dir.mkdir(parents=True, exist_ok=True)
    (motor_dir / "session_log.txt").write_text(
        f"[{start_iso}] Session opened\n"
        f"[{end_iso}] MOTOR ABORTED — see aborted_tests[]\n",
        encoding="utf-8",
    )


def _mk_row(iso: str, v="230.0", i="1.5", p="345.0") -> list[str]:
    # 10-col row matching header written by _write_daily
    return [iso, "0", v, i, p, "0.90", "50.0", "45.0", "42.0", "40.0"]


def test_continuity_detects_a_gap(tmp_path: Path):
    daily = tmp_path / "raw"
    motor = tmp_path / "data" / "TEST01"
    from datetime import datetime, timedelta
    t0 = datetime(2026, 1, 1, 12, 0, 0)
    rows = [_mk_row((t0 + timedelta(seconds=i / 5)).isoformat()) for i in range(20)]
    # Insert a 60-s gap
    rows.append(_mk_row((t0 + timedelta(seconds=60)).isoformat()))
    _write_daily(daily, "20260101", rows)
    _write_session_log(motor, t0.isoformat(), (t0 + timedelta(seconds=70)).isoformat())
    r = session_continuity_report(motor, daily_raw_dir=daily)
    assert isinstance(r, IntegrityReport)
    assert any(g.duration_s >= GAP_THRESHOLD_S for g in r.daily_gaps)


def test_continuity_flags_stale_run(tmp_path: Path):
    daily = tmp_path / "raw"
    motor = tmp_path / "data" / "TEST02"
    from datetime import datetime, timedelta
    t0 = datetime(2026, 1, 2, 12, 0, 0)
    # Long run of identical values — V never changes over STALE_RUN_MIN_LEN + 5 samples
    rows = [_mk_row((t0 + timedelta(seconds=i / 5)).isoformat(), v="0.0")
             for i in range(STALE_RUN_MIN_LEN + 5)]
    _write_daily(daily, "20260102", rows)
    _write_session_log(motor, t0.isoformat(),
                        (t0 + timedelta(seconds=len(rows) / 5)).isoformat())
    r = session_continuity_report(motor, daily_raw_dir=daily)
    assert any(s.run_length >= STALE_RUN_MIN_LEN for s in r.daily_stale_runs)


def test_writes_markdown(tmp_path: Path):
    daily = tmp_path / "raw"
    motor = tmp_path / "data" / "TEST03"
    from datetime import datetime, timedelta
    t0 = datetime(2026, 1, 3, 12, 0, 0)
    rows = [_mk_row((t0 + timedelta(seconds=i / 5)).isoformat()) for i in range(50)]
    _write_daily(daily, "20260103", rows)
    _write_session_log(motor, t0.isoformat(), (t0 + timedelta(seconds=10)).isoformat())
    r = session_continuity_report(motor, daily_raw_dir=daily)
    out = write_integrity_md(motor, r)
    assert out.exists()
    text = out.read_text()
    assert "Data integrity report" in text
    assert "TEST03" in text
