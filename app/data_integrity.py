"""PART N + D-94 — data integrity.

Two entry points:

1. `session_continuity_report(motor_dir)` — walks the motor folder's raw
   CSVs and the daily raw ~/Desktop/TPQI_Data/raw/YYYYMMDD.csv, and
   returns a report of:
     - expected vs received line counts
     - gaps > threshold with timestamp and duration
     - per-field staleness (longest run of identical consecutive values)
     - rejected-line count for the session window
     - column-schema conformity per per-motor CSV

2. `write_integrity_md(motor_dir, report)` — human-readable markdown
   dropped in the motor folder as `data_integrity.md`.

The report is deliberately narrow — it doesn't attempt to diagnose the
CAUSE of gaps. That's done by the live watchdog and the D-94 forensic.
"""
from __future__ import annotations

import csv
import gzip
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

from .config import KKTC_TZ

NOMINAL_SLOW_STREAM_HZ = 5.0
GAP_THRESHOLD_S        = 2.0        # wall-clock Δt above this is a gap
STALE_RUN_MIN_LEN      = 50         # consecutive identical values → suspicious


@dataclass
class Gap:
    at_iso: str
    duration_s: float
    values_before: list[str]
    values_after: list[str]


@dataclass
class StaleRun:
    field_name: str
    run_length: int
    value: str
    starts_at_iso: str


@dataclass
class FieldFreshness:
    """D-98 (V1): per-field freshness on the daily raw window. `fresh_frac`
    is the ratio of unique values to total rows — a proxy for how often
    the underlying sensor actually returned a new reading. Low
    `fresh_frac` on PZEM fields is expected (D-21 round-robin at ~1 Hz
    while raw writes at 5 Hz) and NOT evidence of dead data. Low on
    every field simultaneously IS a dead sensor (motor #4 pattern)."""
    field_name: str
    unique_values: int
    total_rows: int
    fresh_frac_pct: float
    longest_stale_run: int


@dataclass
class IntegrityReport:
    motor_id: str
    generated_at: str
    daily_csv: str | None
    daily_span_s: float | None
    daily_row_count: int
    daily_expected_row_count: int
    daily_capture_efficiency_pct: float | None
    daily_gaps: list[Gap] = field(default_factory=list)
    daily_stale_runs: list[StaleRun] = field(default_factory=list)
    field_freshness: list[FieldFreshness] = field(default_factory=list)
    per_motor_csv_report: dict = field(default_factory=dict)
    rejected_line_count_for_day: int = 0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["daily_gaps"] = [asdict(g) for g in self.daily_gaps]
        d["daily_stale_runs"] = [asdict(s) for s in self.daily_stale_runs]
        d["field_freshness"] = [asdict(f) for f in self.field_freshness]
        return d


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────
def _open_maybe_gz(path: Path):
    if path.suffix == ".gz":
        return gzip.open(path, mode="rt")
    return path.open("r")






def _find_gaps(rows: list[list[str]],
                 ts_col: int = 0,
                 field_cols: Iterable[int] = (2, 3, 4)) -> list[Gap]:
    """Every wall-clock Δt above GAP_THRESHOLD_S becomes a Gap record."""
    out: list[Gap] = []
    for i in range(1, len(rows)):
        try:
            t0 = datetime.fromisoformat(rows[i - 1][ts_col])
            t1 = datetime.fromisoformat(rows[i][ts_col])
        except (ValueError, IndexError):
            continue
        dt = (t1 - t0).total_seconds()
        if dt <= GAP_THRESHOLD_S:
            continue
        out.append(Gap(
            at_iso=t0.isoformat(),
            duration_s=round(dt, 2),
            values_before=[rows[i - 1][c] for c in field_cols if c < len(rows[i - 1])],
            values_after=[rows[i][c] for c in field_cols if c < len(rows[i])],
        ))
    return out


def _find_stale_runs(rows: list[list[str]], hdr: list[str],
                       ts_col: int = 0,
                       field_indexes: Iterable[int] = (2, 3, 4, 5)) -> list[StaleRun]:
    """Consecutive rows with identical value in a monitored field ≥ threshold
    are flagged. Stale runs identify a sensor that is not being refreshed
    from the wire even though the reader thread is alive."""
    out: list[StaleRun] = []
    for col in field_indexes:
        if col >= len(hdr):
            continue
        current_run = 1
        run_start = 0
        for i in range(1, len(rows)):
            if col >= len(rows[i]) or col >= len(rows[i - 1]):
                current_run = 1; continue
            if rows[i][col] == rows[i - 1][col]:
                current_run += 1
            else:
                if current_run >= STALE_RUN_MIN_LEN:
                    out.append(StaleRun(
                        field_name=hdr[col],
                        run_length=current_run,
                        value=rows[i - 1][col],
                        starts_at_iso=rows[run_start][ts_col],
                    ))
                current_run = 1; run_start = i
        if current_run >= STALE_RUN_MIN_LEN:
            out.append(StaleRun(
                field_name=hdr[col], run_length=current_run,
                value=rows[-1][col], starts_at_iso=rows[run_start][ts_col],
            ))
    return out


def _read_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    with _open_maybe_gz(path) as f:
        rdr = csv.reader(f)
        try:
            hdr = next(rdr)
        except StopIteration:
            return [], []
        rows = [r for r in rdr]
    return hdr, rows


# ─────────────────────────────────────────────────────────────────────────────
# Per-motor CSV schema conformity
# ─────────────────────────────────────────────────────────────────────────────
_EXPECTED_HEADERS = {
    "raw_coldstart.csv":   ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable"],
    "raw_noload.csv":      ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable", "state"],
    "raw_operational.csv": ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable", "state"],
    "raw_cycling.csv":     ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable", "state"],
}


def _check_per_motor_csvs(motor_dir: Path) -> dict:
    """Verify each per-motor raw CSV matches its expected schema and count
    rows. Missing files are noted but not errors — the motor may not have
    reached that test phase."""
    out: dict = {}
    for name, expected in _EXPECTED_HEADERS.items():
        p = motor_dir / name
        if not p.exists():
            out[name] = {"present": False}
            continue
        hdr, rows = _read_csv(p)
        # Missing columns are the failure; extra columns are tolerated.
        missing = [c for c in expected if c not in hdr]
        out[name] = {
            "present": True,
            "row_count": len(rows),
            "expected_headers": expected,
            "actual_headers": hdr,
            "missing_columns": missing,
            "schema_ok": not missing,
        }
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Public entrypoints
# ─────────────────────────────────────────────────────────────────────────────
def _expected_rows(span_s: float | None) -> int:
    """D-173: rows a perfect NOMINAL_SLOW_STREAM_HZ stream gives over span_s
    seconds, first to last row inclusive (fence-post: span·Hz intervals + 1).
    The old int(span·Hz) was one row short and truncated — 5 rows over
    0.8 s read 125 %."""
    if not span_s or span_s <= 0:
        return 0
    return round(span_s * NOMINAL_SLOW_STREAM_HZ) + 1


def session_continuity_report(motor_dir: str | Path,
                                daily_raw_dir: str | Path | None = None,
                                ) -> IntegrityReport:
    motor_dir = Path(motor_dir)
    # D-172: archived motors sit one level deeper (archive/pre_2026-10-24/<id>);
    # use the nearest <ancestor>/raw, i.e. TPQI_Data/raw in both layouts.
    daily_root = Path(daily_raw_dir) if daily_raw_dir else next(
        (q / "raw" for q in motor_dir.parents if (q / "raw").is_dir()),
        motor_dir.parent.parent / "raw")

    # Session window from session_log.txt if present, else fall back to
    # the motor folder's earliest / latest per-motor CSV timestamp.
    session_start: datetime | None = None
    session_end:   datetime | None = None
    log_path = motor_dir / "session_log.txt"
    if log_path.exists():
        for line in log_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line.startswith("["):
                continue
            try:
                ts = datetime.fromisoformat(line[1:line.index("]")])
            except (ValueError, IndexError):
                continue
            if session_start is None:
                session_start = ts
            session_end = ts

    per_motor = _check_per_motor_csvs(motor_dir)

    # Daily-raw scan for gaps + stale runs, over the session window
    daily_path: Path | None = None
    if session_start is not None:
        cand = daily_root / f"{session_start.strftime('%Y%m%d')}.csv"
        cand_gz = daily_root / f"{session_start.strftime('%Y%m%d')}.csv.gz"
        daily_path = cand if cand.exists() else (cand_gz if cand_gz.exists() else None)

    daily_rows: list[list[str]] = []
    daily_hdr:  list[str]       = []
    daily_span_s: float | None = None
    if daily_path is not None:
        daily_hdr, all_rows = _read_csv(daily_path)
        if session_start is not None and session_end is not None:
            for r in all_rows:
                try:
                    t = datetime.fromisoformat(r[0])
                except (ValueError, IndexError):
                    continue
                if session_start <= t <= session_end + timedelta(seconds=1):
                    daily_rows.append(r)
        else:
            daily_rows = all_rows
        if len(daily_rows) >= 2:
            try:
                daily_span_s = (datetime.fromisoformat(daily_rows[-1][0])
                                 - datetime.fromisoformat(daily_rows[0][0])
                                 ).total_seconds()
            except (ValueError, IndexError):
                daily_span_s = None

    gaps = _find_gaps(daily_rows) if daily_rows else []
    stale = _find_stale_runs(daily_rows, daily_hdr) if daily_rows else []
    daily_expected = _expected_rows(daily_span_s)
    eff_pct = (100.0 * len(daily_rows) / daily_expected
                if daily_expected > 0 else None)

    # D-98 (V1): per-field freshness on the daily raw window.
    freshness: list[FieldFreshness] = []
    if daily_rows:
        watched = ("V", "I_pzem", "P", "PF", "HZ",
                    "T_fan", "T_shaft", "T_cable", "TAMB")
        for name in watched:
            if name not in daily_hdr:
                continue
            col = daily_hdr.index(name)
            unique: set = set()
            current_run, longest_run = 1, 1
            for i, r in enumerate(daily_rows):
                if col >= len(r):
                    continue
                unique.add(r[col])
                if i and col < len(daily_rows[i - 1]) and \
                        daily_rows[i][col] == daily_rows[i - 1][col]:
                    current_run += 1
                else:
                    longest_run = max(longest_run, current_run)
                    current_run = 1
            longest_run = max(longest_run, current_run)
            freshness.append(FieldFreshness(
                field_name=name,
                unique_values=len(unique),
                total_rows=len(daily_rows),
                fresh_frac_pct=round(100.0 * len(unique) / len(daily_rows), 3),
                longest_stale_run=longest_run,
            ))

    # Rejected-line count for the day window (best effort — a single
    # rejected.log file is shared across days; count lines whose ISO date
    # matches the session start).
    rejected_count = 0
    rej_path = daily_root / "rejected.log"
    if rej_path.exists() and session_start is not None:
        day_prefix = session_start.strftime("%Y-%m-%d")
        with rej_path.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if line.startswith(day_prefix) or line.startswith(
                        session_start.strftime("%Y-%m-%dT")):
                    rejected_count += 1

    notes: list[str] = []
    if eff_pct is not None and eff_pct < 80:
        notes.append(
            f"Capture efficiency {eff_pct:.1f}% (< 80%); daily raw contains "
            f"{len(daily_rows)} rows over {daily_span_s:.0f} s while nominal "
            f"5 Hz would produce {daily_expected}. Investigate serial "
            "reader stalls or Arduino resets.")
    if any(g.duration_s > 60 for g in gaps):
        notes.append(
            f"{sum(1 for g in gaps if g.duration_s > 60)} gap(s) longer than "
            "60 s in the slow stream — most likely a serial-thread stall "
            "or Arduino watchdog reboot. See D-94.")
    if any(s.run_length > 500 for s in stale):
        long_stale = max(s.run_length for s in stale)
        notes.append(
            f"Longest stale run {long_stale} rows — a sensor value did not "
            "change over hundreds of samples; PZEM refresh may have stalled "
            "(D-87) or the sensor is disconnected.")
    # D-98 (V1): dead-sensor signature — every PZEM field has unique count == 1
    # over the whole window means the sensor never returned a real reading.
    if freshness:
        pzem_names = {"V", "I_pzem", "P", "PF"}
        pzem_ff = [f for f in freshness if f.field_name in pzem_names]
        if pzem_ff and all(f.unique_values <= 1 for f in pzem_ff):
            notes.append(
                "DEAD_SENSOR — every PZEM field has one unique value across "
                "the entire window. Motor almost certainly never energised "
                "(SSR never closed) OR the PZEM Modbus link never handshook. "
                "See D-94 for the motor #4 forensic template.")
        elif pzem_ff and all(f.fresh_frac_pct < 1.0 for f in pzem_ff):
            notes.append(
                "PZEM oversampling in effect — per-field freshness < 1 % is "
                "the expected consequence of D-21 (PZEM Modbus 1 Hz round-"
                "robin vs 5 Hz raw-write cadence). Point estimates (median, "
                "mean of unique) are UNAFFECTED; spread/variance estimates "
                "are artificially tight by ~5x.")

    return IntegrityReport(
        motor_id=motor_dir.name,
        generated_at=datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
        daily_csv=str(daily_path) if daily_path else None,
        daily_span_s=round(daily_span_s, 2) if daily_span_s else None,
        daily_row_count=len(daily_rows),
        daily_expected_row_count=daily_expected,
        daily_capture_efficiency_pct=round(eff_pct, 2) if eff_pct is not None else None,
        daily_gaps=sorted(gaps, key=lambda g: -g.duration_s)[:20],
        daily_stale_runs=sorted(stale, key=lambda s: -s.run_length)[:20],
        field_freshness=freshness,
        per_motor_csv_report=per_motor,
        rejected_line_count_for_day=rejected_count,
        notes=notes,
    )


def write_integrity_md(motor_dir: str | Path, report: IntegrityReport) -> Path:
    motor_dir = Path(motor_dir)
    lines: list[str] = []
    lines.append(f"# Data integrity report — {report.motor_id}")
    lines.append("")
    lines.append(f"_Generated: {report.generated_at}_")
    lines.append("")
    lines.append("## Daily slow-stream capture")
    lines.append("")
    if report.daily_csv:
        lines.append(f"- Source: `{report.daily_csv}`")
    lines.append(f"- Row count: **{report.daily_row_count}**")
    if report.daily_span_s is not None:
        lines.append(f"- Span: **{report.daily_span_s} s** "
                     f"({report.daily_span_s/60:.1f} min)")
        lines.append(f"- Expected at 5 Hz: **{report.daily_expected_row_count}**")
    if report.daily_capture_efficiency_pct is not None:
        eff = report.daily_capture_efficiency_pct
        badge = "✅" if eff >= 90 else ("⚠️" if eff >= 60 else "❌")
        lines.append(f"- Capture efficiency: **{eff}%** {badge}")
    lines.append(f"- Rejected lines that day: **{report.rejected_line_count_for_day}**")
    lines.append("")
    if report.daily_gaps:
        lines.append("### Gaps > 2 s (top 20 by duration)")
        lines.append("")
        lines.append("| # | at | duration (s) | V/I/P before | V/I/P after |")
        lines.append("|---:|---|---:|---|---|")
        for i, g in enumerate(report.daily_gaps, 1):
            lines.append(f"| {i} | {g.at_iso} | {g.duration_s} | "
                         f"{'/'.join(g.values_before)} | "
                         f"{'/'.join(g.values_after)} |")
        lines.append("")
    if report.daily_stale_runs:
        lines.append("### Stale runs (top 20 by length)")
        lines.append("")
        lines.append("| # | field | run length | value | starts at |")
        lines.append("|---:|---|---:|---|---|")
        for i, s in enumerate(report.daily_stale_runs, 1):
            lines.append(f"| {i} | {s.field_name} | {s.run_length} | "
                         f"{s.value} | {s.starts_at_iso} |")
        lines.append("")
    if report.field_freshness:
        lines.append("## Per-field freshness on the daily raw window (D-98 / V1)")
        lines.append("")
        lines.append("`fresh_frac_pct` is (unique values / total rows). "
                     "Low for PZEM fields (V, I_pzem, P, PF, HZ) is EXPECTED "
                     "per D-21 (1 Hz round-robin vs 5 Hz raw-write). "
                     "One unique value across the whole window = DEAD sensor.")
        lines.append("")
        lines.append("| field | unique | total | fresh_frac_% | longest_stale_run |")
        lines.append("|---|---:|---:|---:|---:|")
        for f in report.field_freshness:
            lines.append(f"| {f.field_name} | {f.unique_values} | "
                         f"{f.total_rows} | {f.fresh_frac_pct} | "
                         f"{f.longest_stale_run} |")
        lines.append("")
    lines.append("## Per-motor CSV schema conformity")
    lines.append("")
    lines.append("| file | present | rows | schema ok | missing columns |")
    lines.append("|---|---|---:|---|---|")
    for name, rpt in report.per_motor_csv_report.items():
        present = "✅" if rpt.get("present") else "—"
        rows = rpt.get("row_count", "—")
        schema = "✅" if rpt.get("schema_ok") else ("❌" if rpt.get("present") else "—")
        missing = ", ".join(rpt.get("missing_columns", []) or []) or "—"
        lines.append(f"| {name} | {present} | {rows} | {schema} | {missing} |")
    lines.append("")
    if report.notes:
        lines.append("## Notes")
        lines.append("")
        for n in report.notes:
            lines.append(f"- {n}")
        lines.append("")
    out = motor_dir / "data_integrity.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def audit_all(data_root: str | Path) -> list[IntegrityReport]:
    """D-98 (V1): run session_continuity_report against every motor
    under `data_root` and write per-motor data_integrity.md. Returns
    the list of reports for fleet-wide summary."""
    root = Path(data_root)
    out: list[IntegrityReport] = []
    for motor_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        try:
            r = session_continuity_report(motor_dir)
            write_integrity_md(motor_dir, r)
            out.append(r)
        except Exception as e:  # noqa: BLE001
            print(f"! {motor_dir.name}: {e}")
    return out


if __name__ == "__main__":
    import sys as _sys
    from pathlib import Path as _P
    root = _P(_sys.argv[1]) if len(_sys.argv) > 1 else _P.home() / "Desktop/TPQI_Data/data"
    if root.exists():
        for r in audit_all(root):
            print(f"[{r.motor_id}] eff={r.daily_capture_efficiency_pct}% "
                  f"gaps>{GAP_THRESHOLD_S}s={len(r.daily_gaps)}  "
                  f"notes={len(r.notes)}")
            for n in r.notes[:2]:
                print(f"    ! {n[:120]}")
