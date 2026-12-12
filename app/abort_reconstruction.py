"""D-91 (PART F4) — retroactive reconstruction of historical abort events.

Motor #2 (`23082026#2`) recorded four EMERGENCY STOP events in
`session_log.txt` with no operator note. This module scans every motor's
session log + raw CSVs and produces `partial_test_reconstructed.json`
entries for each abort, populated with whatever data is recoverable.
Unrecoverable fields are marked `null` with an explicit reason.

Usage (offline):

    "$PY" -m app.abort_reconstruction  --data-dir ~/Desktop/TPQI_Data

Writes one file per historical abort into the motor folder and returns
a summary dict.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_DATA_DIR = Path.home() / "Desktop" / "TPQI_Data" / "data"

# session_log line format:
#   [2026-08-23T17:43:43+03:00] EMERGENCY STOP triggered — motor flagged interrupted
_LOG_RE = re.compile(
    r"^\[(?P<ts>[^\]]+)\]\s+(?P<msg>.*)$"
)
_ABORT_MARKERS = (
    "EMERGENCY STOP",
    "PAUSED",
    "aborted",
    "abort",
)


@dataclass
class ReconstructedAbort:
    motor_id: str
    timestamp: str                       # from session_log
    trigger_line: str                    # verbatim message
    trigger_type: str                    # "emergency_stop" | "pause" | "abort" | "other"
    preceding_session_events: list = field(default_factory=list)
    following_session_events: list = field(default_factory=list)
    reconstructable_fields: list = field(default_factory=list)
    unrecoverable_reasons: list = field(default_factory=list)
    note: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def _classify(msg: str) -> str:
    msg_lower = msg.lower()
    if "emergency stop" in msg_lower:
        return "emergency_stop"
    if "paused" in msg_lower or "pause" in msg_lower:
        return "pause"
    if "abort" in msg_lower:
        return "abort"
    return "other"


def _load_log(path: Path) -> list[tuple[str, str]]:
    """Return [(timestamp, message), ...] parsed from session_log.txt."""
    out = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _LOG_RE.match(line)
        if m:
            out.append((m.group("ts"), m.group("msg")))
    return out


def reconstruct_for_motor(motor_dir: Path) -> list[ReconstructedAbort]:
    """Scan one motor folder for all abort events and reconstruct what we can."""
    log = _load_log(motor_dir / "session_log.txt")
    aborts: list[ReconstructedAbort] = []
    for i, (ts, msg) in enumerate(log):
        if not any(marker in msg for marker in _ABORT_MARKERS):
            continue
        recon = ReconstructedAbort(
            motor_id=motor_dir.name,
            timestamp=ts,
            trigger_line=msg,
            trigger_type=_classify(msg),
        )
        # Context: 5 events either side
        recon.preceding_session_events = [f"[{t}] {m}" for t, m in log[max(0, i-5):i]]
        recon.following_session_events = [f"[{t}] {m}" for t, m in log[i+1:i+6]]
        # What's on disk that could correspond to this abort's window?
        for csv_name in ("raw_coldstart.csv", "raw_noload.csv",
                          "raw_operational.csv", "raw_cycling.csv"):
            csv_path = motor_dir / csv_name
            if csv_path.exists() and csv_path.stat().st_size > 0:
                recon.reconstructable_fields.append(
                    f"{csv_name} present ({csv_path.stat().st_size} B)")
        # Persisted JSON summaries
        for json_name in ("heating_operational.json", "heating_noload.json",
                          "cycling_test.json", "installation_test.json",
                          "tpqi.json", "diagnostics.json"):
            p = motor_dir / json_name
            if p.exists():
                recon.reconstructable_fields.append(f"{json_name} present")
        # What's unrecoverable
        if not any(f.startswith("session_log") for f in recon.reconstructable_fields):
            recon.unrecoverable_reasons.append(
                "unrecoverable: operator note field was never captured (dialog "
                "did not exist in the app at the time of the abort — D-91 "
                "fixes this going forward)")
        if recon.trigger_type == "emergency_stop":
            recon.note = (
                "EMERGENCY STOP reconstructed from session_log. Operator "
                "reason/severity/would-run-again fields are unrecoverable — "
                "surface this in the review UI and the report as an abort "
                "WITH a missing-note flag."
            )
        elif recon.trigger_type == "pause":
            recon.note = (
                "PAUSE event reconstructed. If followed by a Session-opened "
                "resume line, the test likely continued; if followed by an "
                "EMERGENCY STOP, this pause was the operator's on-ramp to "
                "the stop."
            )
        aborts.append(recon)
    return aborts


def reconstruct_all(data_dir: Path = DEFAULT_DATA_DIR,
                     write: bool = True) -> dict:
    """Reconstruct aborts for every motor under `data_dir`. Returns a
    summary dict; when `write=True`, also persists per-motor
    `partial_test_reconstructed.json` files."""
    summary = {"motors_scanned": 0, "aborts_per_motor": {}, "total_aborts": 0}
    for motor_dir in sorted(Path(data_dir).iterdir()):
        if not motor_dir.is_dir():
            continue
        summary["motors_scanned"] += 1
        aborts = reconstruct_for_motor(motor_dir)
        summary["aborts_per_motor"][motor_dir.name] = len(aborts)
        summary["total_aborts"] += len(aborts)
        if write and aborts:
            out = motor_dir / "partial_test_reconstructed.json"
            out.write_text(json.dumps(
                {"motor_id": motor_dir.name,
                 "reconstructed_aborts": [a.as_dict() for a in aborts]},
                indent=2))
    return summary


def _cli() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    ap.add_argument("--dry-run", action="store_true",
                     help="Print summary only; do not write files.")
    args = ap.parse_args()
    summary = reconstruct_all(args.data_dir, write=not args.dry_run)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
