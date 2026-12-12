"""python -m tpqi_reports --out DIR   (fleet + one report per motor, inventory, features JSON)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import analysis as A
from . import figures as F
from . import inventory, pdf


def inventory_summary(inv) -> list[list[str]]:
    rows = [["Group", "Files", "Rows", "Issues found"]]
    for (gen, kind), g in inv.groupby(["generation", "kind"]):
        issues = []
        if (g.rows == 0).any():
            issues.append(f"{int((g.rows == 0).sum())} empty file(s)")
        if g.malformed_lines.sum():
            issues.append(f"{int(g.malformed_lines.sum())} malformed lines (column count changed mid-file)")
        if g.invalid_rows.sum() and kind.startswith("motor run"):
            issues.append(f"{int(g.invalid_rows.sum())} rows of about −0.06 A with the motor off "
                          "(offset b of calibration ct_20261024_145428; not energised, not used)")
        elif g.invalid_rows.sum():
            issues.append(f"{int(g.invalid_rows.sum())} out-of-range rows (kept in raw, excluded from analysis)")
        if g.dead_channels.ne("-").any():
            issues.append("dead channels: " + ",".join(sorted({c for s in g.dead_channels if s != '-' for c in s.split(';')})))
        issues.append(g.comparable_with_new.iloc[0])
        rows.append([f"{gen}: {kind}", str(len(g)), f"{int(g.rows.sum()):,}", "; ".join(issues)])
    return rows


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="tpqi_reports")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--motor", action="append", help="limit per-motor reports (default: all)")
    a = ap.parse_args(argv)
    out = a.out
    out.mkdir(parents=True, exist_ok=True)
    inv = inventory.build()
    inv.to_csv(out / "DATA_INVENTORY.csv", index=False)
    inv_rows = inventory_summary(inv)
    raw = [A.ROOT / "raw" / f"{A.DAY}{s}.csv" for s in ("", "_pzem", "_vib")] + [A.ROOT / "calibration" / A.calibration(A.DAY)["file"]]
    figs = F.all_fleet(out / "figures")
    pdf.build(out / "MotorPass_Fleet_Report_24Oct2026.pdf", figs, list(A.MOTORS), inv_rows, raw,
              "Fleet report: three motors, 24 Oct 2026")
    from . import motor_report
    feats = {}
    for m in a.motor or A.MOTORS:
        feats[m] = A.motor_features(m)
        motor_report(m, out)
    (out / "features.json").write_text(json.dumps(feats, indent=1, ensure_ascii=False))
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
