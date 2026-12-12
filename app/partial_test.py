"""D-91 (PART F) — abort/pause data preservation + mandatory operator note.

Nothing is ever discarded. On pause, abort, emergency stop, crash, or
serial loss, the app writes a complete `partial_test.json` alongside the
motor's other artifacts. Every captured sample (electrical, thermal,
vibration) is retained; the raw CSV is preserved with an explicit
truncation marker; the operator provides a mandatory single-select
reason + free-text description + severity + would-run-again decision.

Aborted tests are FINDINGS, not failures. A motor that vibrates too
much when unbolted IS the result of Sub-Study D — surface it.

The mandatory-note dialog is enforced by the UI (test_screen.py wiring
in D-91). The schema below is what the UI collects and persists.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from .config import KKTC_TZ

REASON_OPTIONS = [
    "excessive_vibration",
    "excessive_noise",
    "smell_or_smoke",
    "excessive_temperature",
    "mechanical_interference",
    "electrical_anomaly",
    "operator_safety_concern",
    "equipment_failure",
    "external_interruption",
    "other",
]

SEVERITY_OPTIONS = ["informational", "concerning", "dangerous"]

RUN_AGAIN_OPTIONS = ["yes", "no", "not_without_modification"]


@dataclass
class AbortNote:
    """Mandatory operator input after any pause/abort/E-stop. Dialog does
    not close until every field passes validation."""
    reason: str                          # one of REASON_OPTIONS
    description: str                     # free text, minimum 10 chars
    severity: str                        # one of SEVERITY_OPTIONS
    would_run_again: str                 # one of RUN_AGAIN_OPTIONS

    def validate(self) -> tuple[bool, str]:
        if self.reason not in REASON_OPTIONS:
            return False, f"reason must be one of {REASON_OPTIONS}"
        if not self.description or len(self.description.strip()) < 10:
            return False, "description must be at least 10 characters"
        if self.severity not in SEVERITY_OPTIONS:
            return False, f"severity must be one of {SEVERITY_OPTIONS}"
        if self.would_run_again not in RUN_AGAIN_OPTIONS:
            return False, f"would_run_again must be one of {RUN_AGAIN_OPTIONS}"
        return True, ""

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class PartialTest:
    """Complete snapshot of a test that was interrupted before natural
    completion. Written to partial_test.json in the motor folder."""
    motor_id: str
    dated: str
    test_kind: str                       # "coldstart_pf" | "noload" | "operational" | "cycling" | "pump" | "unknown"
    trigger: str                         # "pause" | "abort" | "emergency_stop" | "crash" | "serial_loss"
    duration_completed_s: float
    duration_planned_s: float | None     # None if the test had no fixed planned length
    completion_fraction: float | None    # 0.0-1.0
    # Full slow-stream snapshot (median-of-window electrical + last thermal)
    v_median: float | None = None
    i_median: float | None = None
    p_median: float | None = None
    pf_median: float | None = None
    t_fan_end: float | None = None
    t_shaft_end: float | None = None
    t_cable_end: float | None = None
    tamb_end: float | None = None
    # Vibration snapshot on the truncated window
    vib_broadband_rms_g: float | None = None
    vib_band_rms_low_g: float | None = None
    # Raw-CSV retention
    raw_csv_path: str | None = None
    raw_csv_truncated_at_row: int | None = None
    raw_csv_bytes: int | None = None
    # Operator input
    operator_note: dict | None = None    # AbortNote.as_dict() or None if dialog skipped by crash
    # Findings-not-failure classification (F3 mandate)
    is_finding: bool = True              # aborted tests are findings by default
    finding_note: str = ""

    def as_dict(self) -> dict:
        return asdict(self)

    def save(self, motor_dir: Path) -> Path:
        """Persist to partial_test.json in the motor folder. Idempotent —
        if a previous partial_test.json exists, append a numbered suffix so
        multiple aborts on the same motor are all preserved (mandate: nothing
        discarded)."""
        motor_dir = Path(motor_dir)
        path = motor_dir / "partial_test.json"
        i = 1
        while path.exists():
            i += 1
            path = motor_dir / f"partial_test_{i}.json"
        path.write_text(json.dumps(self.as_dict(), indent=2))
        return path


def make_partial_test(motor_id: str, test_kind: str, trigger: str,
                       duration_completed_s: float,
                       duration_planned_s: float | None = None,
                       samples: list | None = None,
                       vib_samples: list | None = None,
                       raw_csv_path: str | None = None,
                       raw_csv_truncated_at_row: int | None = None,
                       operator_note: AbortNote | None = None,
                       finding_note: str = "",
                       ) -> PartialTest:
    """Assemble a PartialTest from live-collected samples (list of dicts with
    V/I/P/PF/T_fan/T_shaft/T_cable/TAMB keys). Missing fields fall back to None."""
    samples = samples or []
    completion = None
    if duration_planned_s and duration_planned_s > 0:
        completion = round(min(1.0, duration_completed_s / duration_planned_s), 3)

    def _median(field: str) -> float | None:
        vals = [s.get(field) for s in samples if s.get(field) is not None]
        vals = [v for v in vals if isinstance(v, (int, float))]
        if not vals:
            return None
        vals = sorted(vals)
        return round(vals[len(vals) // 2], 3)

    def _last(field: str) -> float | None:
        for s in reversed(samples):
            v = s.get(field)
            if v is not None:
                return round(float(v), 3)
        return None

    vib_rms = None; vib_low = None
    if vib_samples:
        try:
            import numpy as np

            from .vibration_metrics import compute_metrics
            mag = np.sqrt(sum((np.array([s.get(ax, 0.0) for s in vib_samples]))**2
                              for ax in ("ax", "ay", "az")))
            m = compute_metrics(mag, fs_nominal_hz=100.0)
            vib_rms = m.broadband_rms_g
            vib_low = m.band_rms_low_g
        except Exception:
            pass

    raw_bytes = None
    if raw_csv_path:
        try:
            raw_bytes = Path(raw_csv_path).stat().st_size
        except OSError:
            pass

    return PartialTest(
        motor_id=motor_id,
        dated=datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
        test_kind=test_kind,
        trigger=trigger,
        duration_completed_s=round(duration_completed_s, 3),
        duration_planned_s=duration_planned_s,
        completion_fraction=completion,
        v_median=_median("V"), i_median=_median("I"),
        p_median=_median("P"), pf_median=_median("PF"),
        t_fan_end=_last("T_fan"), t_shaft_end=_last("T_shaft"),
        t_cable_end=_last("T_cable"), tamb_end=_last("TAMB"),
        vib_broadband_rms_g=vib_rms, vib_band_rms_low_g=vib_low,
        raw_csv_path=str(raw_csv_path) if raw_csv_path else None,
        raw_csv_truncated_at_row=raw_csv_truncated_at_row,
        raw_csv_bytes=raw_bytes,
        operator_note=operator_note.as_dict() if operator_note else None,
        finding_note=finding_note,
    )
