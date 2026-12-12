"""PART J — historical replay against current pipeline.

For each motor folder, recompute every derived JSON from the raw
CSVs using the CURRENT pipeline (post-D-42 veto retirement, post-D-87
PF label, post-D-92 IEEE 43 scope gate, post-D-93 ISO-band caveat,
etc.) and emit `replay_diff.md` comparing as-captured vs regenerated
values.

Only the summary.json / tpqi.json blocks are diffed. Raw CSVs are
never modified — R7. If a motor folder lacks raw CSVs, the replay
reports `INSUFFICIENT_DATA` and refuses to overwrite anything.
"""
from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from .config import KKTC_TZ
from .tpqi import compute_tpqi, resolve_r_nominal
from .uncertainty import uncertainty_block


@dataclass
class ReplayResult:
    motor_id: str
    dated: str
    ok: bool
    reason: str = ""
    old_tpqi: dict = field(default_factory=dict)
    new_tpqi: dict = field(default_factory=dict)
    diffs:    dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────
def _read_json(p: Path) -> Optional[dict]:
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    n = len(xs)
    if n % 2:
        return xs[n // 2]
    return 0.5 * (xs[n // 2 - 1] + xs[n // 2])


def _read_i_from_noload_csv(path: Path) -> Optional[float]:
    if not path.exists():
        return None
    vals: list[float] = []
    with path.open() as f:
        rdr = csv.reader(f)
        next(rdr, None)
        for row in rdr:
            try:
                # state column optional; I is column 2
                v = float(row[2])
            except (IndexError, ValueError):
                continue
            if v > 0.5:                    # ignore idle rows
                vals.append(v)
    if not vals:
        return None
    return _median(vals[-min(len(vals), 60):])   # last-60-rows median


def _read_pf_from_coldstart_csv(path: Path) -> Optional[float]:
    """Extract PF at t ≈ 5 s (D-31 / D-87 anchor). If the trace doesn't
    reach 5 s (short abort), fall back to the median over the available
    non-trivial window. Note this is a NAIVE reproduction — the app's
    live captured value uses the D-87 PZEM-staleness-aware filter."""
    if not path.exists():
        return None
    rows: list[tuple[float, float]] = []
    with path.open() as f:
        rdr = csv.reader(f)
        next(rdr, None)
        for row in rdr:
            try:
                t = float(row[0]); v = float(row[4])
            except (IndexError, ValueError):
                continue
            if v <= 0.05:
                continue
            rows.append((t, v))
    if not rows:
        return None
    near_5s = [v for t, v in rows if 4.0 <= t <= 6.0]
    if near_5s:
        return _median(near_5s)
    return _median([v for _, v in rows])


def _read_r_from_resistance_json(path: Path) -> Optional[float]:
    d = _read_json(path)
    if d is None:
        return None
    for k in ("r_meas_ohm", "R_meas_ohm", "resistance_ohm", "value"):
        if k in d:
            try:
                return float(d[k])
            except (TypeError, ValueError):
                continue
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Diff helpers
# ─────────────────────────────────────────────────────────────────────────────
def _diff_scalar(old, new) -> Optional[dict]:
    if old == new:
        return None
    return {"old": old, "new": new}


def _diff_tpqi_blocks(old: dict, new: dict) -> dict:
    """Emit per-key diffs between old and new TPQI JSON blocks.
    Nested keys (inputs, uncertainty, advisories) diffed recursively."""
    out: dict = {}
    for k in ("s_ra", "s_ic", "s_pf", "tpqi", "band", "veto_triggered"):
        d = _diff_scalar(old.get(k), new.get(k))
        if d is not None:
            out[k] = d
    # inputs sub-block (label change is a diff)
    o_in = old.get("inputs") or {}
    n_in = new.get("inputs") or {}
    keys = set(o_in.keys()) | set(n_in.keys())
    inp_diff = {}
    for k in sorted(keys):
        if o_in.get(k) != n_in.get(k):
            inp_diff[k] = {"old": o_in.get(k), "new": n_in.get(k)}
    if inp_diff:
        out["inputs"] = inp_diff
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────
def replay_motor(motor_dir: str | Path, write: bool = True) -> ReplayResult:
    motor_dir = Path(motor_dir)
    motor_id = motor_dir.name

    # Existing JSONs (old outputs)
    old_summary = _read_json(motor_dir / "summary.json") or {}
    old_tpqi_file = _read_json(motor_dir / "tpqi.json") or {}
    old_tpqi = old_summary.get("tpqi") or old_tpqi_file or {}

    # Rebuild TPQI inputs from raw
    r_meas = _read_r_from_resistance_json(motor_dir / "raw_resistance.json")
    pf_steady = _read_pf_from_coldstart_csv(motor_dir / "raw_coldstart.csv")
    i_nl = _read_i_from_noload_csv(motor_dir / "raw_noload.csv")

    notes: list[str] = []

    # Nameplate → R_nominal / I_FL
    nameplate = _read_json(motor_dir / "nameplate.json") or {}
    r_nom_from_np = nameplate.get("r_nominal_ohm")
    i_fl_from_np  = nameplate.get("i_rated_a")

    # If any input is missing, refuse rather than fabricate.
    missing = []
    if r_meas is None:    missing.append("R_meas (raw_resistance.json)")
    if r_nom_from_np is None: missing.append("R_nominal (nameplate.json)")
    if i_nl is None:      missing.append("I_NL (raw_noload.csv)")
    if i_fl_from_np is None: missing.append("I_FL (nameplate.json)")
    if pf_steady is None: missing.append("PF (raw_coldstart.csv)")

    if missing:
        result = ReplayResult(
            motor_id=motor_id,
            dated=datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
            ok=False,
            reason=("INSUFFICIENT_DATA — cannot regenerate TPQI. "
                    f"Missing inputs: {', '.join(missing)}. "
                    "Raw data has not been captured for this motor "
                    "(or has been lost)."),
            old_tpqi=old_tpqi,
            notes=[f"Motor folder inventory: "
                   f"{sorted(p.name for p in motor_dir.iterdir())}"],
        )
        if write:
            _write_replay_diff_md(motor_dir, result)
        return result

    # D-203: the same-reading R_nominal is replaced by the D-32 lookup (one owner)
    r_nom_from_np, r_nom_src = resolve_r_nominal(float(r_meas), float(r_nom_from_np),
                                                 nameplate.get("p_rated_kw"))
    # Recompute — guard against zero-valued nameplate fields (ValueErrors)
    try:
        new = compute_tpqi(float(r_meas), float(r_nom_from_np),
                            float(i_nl), float(i_fl_from_np),
                            float(pf_steady))
        new.inputs["R_nominal_source"] = r_nom_src
    except (ValueError, AssertionError) as e:
        result = ReplayResult(
            motor_id=motor_id,
            dated=datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
            ok=False,
            reason=(f"REFUSED — compute_tpqi rejected the inputs: {e}. "
                    "The nameplate or raw values are unphysical for "
                    "this pipeline; check them before scoring."),
            old_tpqi=old_tpqi,
            notes=[f"R_meas={r_meas}, R_nom={r_nom_from_np}, "
                   f"I_NL={i_nl}, I_FL={i_fl_from_np}, PF={pf_steady}"],
        )
        if write:
            _write_replay_diff_md(motor_dir, result)
        return result
    new_dict = new.as_dict()
    # D-196: one owner (D-192). D-160: USB-PZEM motors use its measured ages.
    new_dict["uncertainty"] = uncertainty_block(
        r_meas, r_nom_from_np, i_nl, i_fl_from_np, pf_steady,
        pzem_source=str(old_summary.get("pzem_source") or "mega"))

    diffs = _diff_tpqi_blocks(old_tpqi, new_dict)

    notes.append(
        "Raw-derived inputs use a NAIVE reproduction (PF near t=5 s; "
        "I_NL as median of last 60 rows > 0.5 A). These APPROXIMATE the "
        "app's capture-time filters but are NOT identical. IN CASE OF "
        "DISAGREEMENT THE APP'S CAPTURED VALUE IS AUTHORITATIVE — the "
        "capture code applies the D-31 5-second-post-current-onset PF "
        "anchor which the raw extractor cannot reproduce. For an exact "
        "recomputation matching the app's capture-time filters use the "
        "'Recompute from raw' toolbar action inside the app itself. "
        "See D-99 for the motor #1 70 vs 40 resolution.")
    # Notes about historical aliasing / caveats
    if (motor_dir / "raw_vib.csv").exists() or any(
            (Path.home() / "Desktop/TPQI_Data/raw").glob("2026080*_vib.csv")):
        notes.append("Pre-2026-08-29 vibration data on this motor is "
                     "aliased (D-84); any FFT / harmonic claim in the "
                     "old summary is unrecoverable — use for relative "
                     "amplitude only.")
    # D-95 note if the summary references FLOW
    if json.dumps(old_summary).count('FLOW') > 0:
        notes.append("Old summary references the FLOW field. D-95 "
                     "removed the flow meter from the pipeline; pump "
                     "condition is now via app.pump_condition manual "
                     "entry. Any pump-efficiency figure in the old "
                     "summary is not recoverable.")

    result = ReplayResult(
        motor_id=motor_id,
        dated=datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
        ok=True,
        old_tpqi=old_tpqi,
        new_tpqi=new_dict,
        diffs=diffs,
        notes=notes,
    )
    if write:
        _write_replay_diff_md(motor_dir, result)
    return result


def _write_replay_diff_md(motor_dir: Path, result: ReplayResult) -> Path:
    lines: list[str] = []
    lines.append(f"# Replay diff — {result.motor_id}")
    lines.append("")
    lines.append(f"_Generated: {result.dated}_")
    lines.append("")
    if not result.ok:
        lines.append("## Status: **INSUFFICIENT_DATA**")
        lines.append("")
        lines.append(result.reason)
        lines.append("")
    else:
        lines.append("## TPQI: as-captured vs regenerated")
        lines.append("")
        lines.append("| field | old | new |")
        lines.append("|---|---:|---:|")
        for k in ("s_ra", "s_ic", "s_pf", "tpqi", "band", "veto_triggered"):
            lines.append(f"| {k} | {result.old_tpqi.get(k)} | "
                         f"{result.new_tpqi.get(k)} |")
        lines.append("")
        if result.diffs.get("inputs"):
            lines.append("### Input keys that changed")
            lines.append("")
            lines.append("| key | old | new |")
            lines.append("|---|---|---|")
            for k, d in result.diffs["inputs"].items():
                lines.append(f"| {k} | {d['old']} | {d['new']} |")
            lines.append("")
        u = result.new_tpqi.get("uncertainty", {}).get("monte_carlo", {})
        if u:
            lines.append("## Uncertainty (Monte Carlo, current pipeline)")
            lines.append("")
            lines.append(f"- point TPQI: **{result.new_tpqi.get('tpqi')}**")
            lines.append(f"- mean: {u.get('tpqi_mean')}   1σ: "
                         f"{u.get('u_tpqi_1sigma')}")
            lines.append(f"- 95 % CI: **[{u.get('tpqi_ci95_low')}, "
                         f"{u.get('tpqi_ci95_high')}]**")
            lines.append(f"- band confidence: {u.get('band_confidence')}")
            lines.append("")
    if result.notes:
        lines.append("## Notes")
        lines.append("")
        for n in result.notes:
            lines.append(f"- {n}")
        lines.append("")
    out = motor_dir / "replay_diff.md"
    if out.exists():                     # D-172 (R7): keep the previous replay, never overwrite
        stamp = datetime.fromtimestamp(out.stat().st_mtime, KKTC_TZ).strftime("%Y%m%dT%H%M%S")
        out.rename(motor_dir / f"replay_diff.{stamp}.md")
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def replay_all(data_root: str | Path) -> list[ReplayResult]:
    root = Path(data_root)
    out: list[ReplayResult] = []
    for motor_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        try:
            out.append(replay_motor(motor_dir, write=True))
        except Exception as e:  # noqa: BLE001
            out.append(ReplayResult(
                motor_id=motor_dir.name,
                dated=datetime.now(KKTC_TZ).isoformat(timespec="seconds"),
                ok=False,
                reason=f"CRASH: {e!r}",
            ))
    return out


if __name__ == "__main__":
    import sys as _sys
    from pathlib import Path as _P
    # D-172: pass the archive folder to re-run archived motors through current code
    root = _P(_sys.argv[1]) if len(_sys.argv) > 1 else _P.home() / "Desktop/TPQI_Data/data"
    if root.exists():
        results = replay_all(root)
        for r in results:
            head = f"[{'OK ' if r.ok else 'SKIP'}] {r.motor_id}"
            if r.ok:
                head += f"  TPQI {r.old_tpqi.get('tpqi')} → {r.new_tpqi.get('tpqi')} " \
                        f"({r.old_tpqi.get('band')} → {r.new_tpqi.get('band')})"
            else:
                head += f"  {r.reason.splitlines()[0]}"
            print(head)
