"""MotorPass automated engineering reports (D-232)."""

from __future__ import annotations

from pathlib import Path


def motor_report(m: str, out_dir: Path, card: dict | None = None) -> Path:
    """One motor's PDF (figures + features + comparison from its card). Raw data read-only."""
    from . import analysis as A
    from . import figures as F
    from . import pdf

    out_dir = Path(out_dir)
    day = A.day_of(m)
    src = [A.ROOT / "raw" / f"{day}{s}.csv" for s in ("", "_pzem", "_vib")]
    src += [A.ROOT / "calibration" / A.calibration(day)["file"]]
    src += [A.ROOT / "data" / m / f for f in ("nameplate.json", "raw_resistance.json", "pi_test.json")]
    title = f"Motor report {card['motor_id'] if card else m}"
    out = out_dir / f"MotorPass_Report_{(card['motor_id'] if card else m).replace('#', '-')}_{day}.pdf"
    return pdf.build(out, F.for_motor(m, out_dir / "figures"), [m], None, [p for p in src if p.exists()], title, card)
