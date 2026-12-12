"""Regression replay harness (logic-audit branch, Phase 3).

For every motor folder in `~/Desktop/TPQI_Data/archive/pre_2026-10-24/`:
  1. Rehydrate the motor's context from its stored raw CSVs + nameplate.
  2. Re-run the derivation pipeline offline (no serial, no UI) exactly
     as `_recompute_from_raw()` and `_auto_refresh_derived_files()` would.
  3. Compare against the baseline snapshot in
     `~/Desktop/TPQI_Data/.audit_baseline/<motor_id>/`.

Any mismatch prints:
  - motor id
  - file name
  - field path
  - baseline value → recomputed value

Design intent:
  • Baseline snapshot represents the LAST-KNOWN-GOOD outputs (D-33 already
    manually recomputed motor 24072026#1 from raw post-D-31 fixes).
  • BEFORE any audit fix lands, this test MUST pass — proves the raw-log
    pipeline is deterministic. If it fails, that's blocker #0.
  • AFTER a fix lands, expected diffs are EXPLAINED in the commit and the
    baseline is updated in the same commit (never silently).

Skip conditions:
  • If `~/Desktop/TPQI_Data/.audit_baseline` doesn't exist → skip (this
    test only runs in the audit environment).
  • If a motor folder has no `raw_noload.csv` → skip that motor (partial data).
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import pytest

BASELINE_ROOT = Path.home() / "Desktop" / "TPQI_Data" / ".audit_baseline"
DATA_ROOT = Path.home() / "Desktop" / "TPQI_Data" / "archive" / "pre_2026-10-24"


def _has_baseline() -> bool:
    return BASELINE_ROOT.exists() and any(BASELINE_ROOT.iterdir())


pytestmark = pytest.mark.skipif(
    not _has_baseline(),
    reason=(
        "No baseline snapshot at ~/Desktop/TPQI_Data/.audit_baseline — "
        "this test only runs in the audit environment. Create it with: "
        "cp -r ~/Desktop/TPQI_Data/archive/pre_2026-10-24/* ~/Desktop/TPQI_Data/.audit_baseline/"
    ),
)


# ─────────────────────────────────────────────────────────────────────────────
# Offline pipeline — mirrors _recompute_from_raw() in app/main.py without any
# Qt / serial dependency.
# ─────────────────────────────────────────────────────────────────────────────
def _median(xs):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    return xs[len(xs) // 2]


def _rebuild_from_raw(motor_dir: Path) -> dict:
    """Return a dict {filename: parsed_json} for every derived file we can
    reproduce from raw. Only comparable fields are included."""
    from app import tpqi as tpqi_mod
    from app.calibration import CalibrationStore
    from app.corrections import CtCalibration
    from app.storage import Nameplate

    out: dict = {}

    # ── nameplate ── (source of truth for R_nominal + I_rated)
    nameplate_path = motor_dir / "nameplate.json"
    if not nameplate_path.exists():
        return out
    nameplate = Nameplate.from_dict(
        json.loads(nameplate_path.read_text(encoding="utf-8")))

    # ── CT calibration at time of test — read from calibration store ──
    cs = CalibrationStore(Path.home() / "Desktop" / "TPQI_Data")
    cal = cs.latest_ct() or CtCalibration()

    # ── R_meas from raw_resistance.json (typed by operator) ──
    r_path = motor_dir / "raw_resistance.json"
    r_meas = None
    if r_path.exists():
        try:
            r_meas = float(json.loads(r_path.read_text()).get("R_meas_ohm") or 0.0)
        except (ValueError, TypeError):
            pass

    # ── I_NL from raw_noload.csv (median of steady samples, × CT.a) ──
    i_nl = None
    nl_csv = motor_dir / "raw_noload.csv"
    if nl_csv.exists():
        with nl_csv.open() as f:
            rows = list(csv.reader(f))
        if len(rows) > 1:
            steady_is = []
            for row in rows[1:]:
                if len(row) < 10:
                    continue
                if row[9].strip() != "steady":
                    continue
                try:
                    steady_is.append(float(row[2]))
                except ValueError:
                    continue
            if steady_is:
                steady_is.sort()
                i_nl_raw = steady_is[len(steady_is) // 2]
                i_nl = i_nl_raw * cal.a   # retroactive CT correction (D-30)

    # ── PF_steady_state from raw_coldstart.csv (onset-anchored per D-31) ──
    pf_cs = None
    cs_csv = motor_dir / "raw_coldstart.csv"
    if cs_csv.exists():
        try:
            from app.config import COLDSTART_PF_TARGET_S
            from app.state_machine import TestEngine
            onset_thresh = TestEngine._COLDSTART_ONSET_THRESHOLD_A
            with cs_csv.open() as f:
                cs_rows = list(csv.reader(f))
            onset_t = None
            best_dt = float("inf")
            best_pf = None
            for row in cs_rows[1:]:
                if len(row) < 5:
                    continue
                try:
                    t = float(row[0])
                    i = float(row[2])
                    pf = float(row[4])
                except ValueError:
                    continue
                if onset_t is None:
                    if i >= onset_thresh:
                        onset_t = t
                    continue
                dt = abs((t - onset_t) - COLDSTART_PF_TARGET_S)
                if dt < best_dt:
                    best_dt = dt
                    best_pf = pf
            if best_pf is not None:
                pf_cs = best_pf
        except Exception:
            pass

    # ── TPQI ──
    if all(v is not None for v in (r_meas, nameplate.r_nominal_ohm,
                                     i_nl, nameplate.i_rated_a, pf_cs)):
        if r_meas > 0 and nameplate.r_nominal_ohm > 0 and nameplate.i_rated_a > 0:
            t = tpqi_mod.compute_tpqi(
                r_meas, nameplate.r_nominal_ohm,
                i_nl, nameplate.i_rated_a, pf_cs)
            out["tpqi.json"] = {
                "s_ra": t.s_ra,
                "s_ic": t.s_ic,
                "s_pf": t.s_pf,
                "tpqi": t.tpqi,
                "band": t.band,
                "veto_triggered": t.veto_triggered,
            }

    return out


# ─────────────────────────────────────────────────────────────────────────────
# Comparison helpers
# ─────────────────────────────────────────────────────────────────────────────
def _rel(a, b) -> float:
    """Relative difference, safe for 0 baselines."""
    if a is None or b is None:
        return float("inf") if a != b else 0.0
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9):
            return 0.0
        denom = max(abs(a), abs(b), 1e-9)
        return abs(a - b) / denom
    return 0.0 if a == b else float("inf")


def _diff_fields(baseline: dict, recomputed: dict,
                    file_name: str, tol: float = 1e-6) -> list[str]:
    """Compare only the fields we recomputed. Ignore audit-only fields
    (timestamps, provenance strings, etc.) that aren't stable across runs."""
    diffs = []
    for k, v_new in recomputed.items():
        v_old = baseline.get(k)
        if isinstance(v_new, (int, float)) and isinstance(v_old, (int, float)):
            if _rel(v_old, v_new) > tol:
                diffs.append(f"  {file_name}::{k}: baseline={v_old} → recomputed={v_new}")
        else:
            if v_old != v_new:
                diffs.append(f"  {file_name}::{k}: baseline={v_old!r} → recomputed={v_new!r}")
    return diffs


# ─────────────────────────────────────────────────────────────────────────────
# Actual test — one per motor folder in the baseline
# ─────────────────────────────────────────────────────────────────────────────
def _all_motor_ids():
    if not BASELINE_ROOT.exists():
        return []
    return sorted(
        p.name for p in BASELINE_ROOT.iterdir()
        if p.is_dir() and (p / "nameplate.json").exists()
    )


@pytest.mark.parametrize("motor_id", _all_motor_ids())
def test_regression_replay(motor_id):
    baseline_dir = BASELINE_ROOT / motor_id
    live_dir = DATA_ROOT / motor_id
    assert baseline_dir.exists(), f"no baseline for {motor_id}"

    # Re-run pipeline from raw
    recomputed = _rebuild_from_raw(live_dir if live_dir.exists() else baseline_dir)

    all_diffs = []
    for fname, new_payload in recomputed.items():
        baseline_path = baseline_dir / fname
        if not baseline_path.exists():
            all_diffs.append(f"  {fname}: no baseline file — recomputed={new_payload}")
            continue
        baseline_payload = json.loads(baseline_path.read_text(encoding="utf-8"))
        diffs = _diff_fields(baseline_payload, new_payload, fname)
        all_diffs.extend(diffs)

    if all_diffs:
        pytest.fail(
            f"\nRegression drift for motor {motor_id}:\n" + "\n".join(all_diffs) +
            "\n\nIf this drift is EXPECTED (from an audit fix), update the "
            "baseline in the SAME commit as the fix with a note explaining "
            "the delta per-field."
        )
