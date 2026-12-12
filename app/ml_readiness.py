"""D-75 (Session 3) — Logistic-regression readiness harness.

Gated behind CLASSIFIER_MODE_AUTOFLIP_N (=30). Until the fleet has ≥30
motors with Mehmet grades AND post-repair follow-up, this module reports
"not enough data" and refuses to fit anything.

When the gate opens, `build_design_matrix()` produces (X, y) suitable for
sklearn.LogisticRegression (whichever version the operator installs at
that time — no sklearn dependency committed today; YAGNI).

Feature set — from Session-2 D-45 weight-derivation discussion:
    x1 = R_ratio            (R_meas / R_nominal)
    x2 = I_ratio            (I_NL / I_FL)
    x3 = PF_steady_state  (D-87 rename; historical JSONs use "PF_coldstart")
    x4 = dT_t_shaft_c            (bearing-zone rise, D-39 T_shaft semantics)
    x5 = vib_ratio          (Sub-D)
    x6 = cycling_drift_max_pct
    x7 = cap_delta_run_pct

Labels — from Mehmet's expert_grade.json (D-72):
    y = 1 if grade_0_100 >= 60 else 0    (binary HIGH-quality)

Refit is offered when N crosses AUTOFLIP; operator ticks a button that
computes 5-fold CV Brier score for the current D-45 weights vs the
logistic fit. Adopt the logistic weights only if Brier improves by >0.05
(D-45 refit rule).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .config import CLASSIFIER_MODE_AUTOFLIP_N


@dataclass
class ReadinessReport:
    n_motors: int
    n_labelled: int
    ready: bool
    reason: str

    def as_dict(self) -> dict:
        return {"n_motors": self.n_motors, "n_labelled": self.n_labelled,
                "ready": self.ready, "reason": self.reason}


def readiness(base_dir: Path) -> ReadinessReport:
    """Count motors with BOTH tpqi.json AND expert_grade.json.
    Ready when count >= CLASSIFIER_MODE_AUTOFLIP_N."""
    data_root = Path(base_dir) / "data"
    if not data_root.exists():
        return ReadinessReport(0, 0, False, "no data/ directory")
    n_motors = sum(1 for p in data_root.iterdir() if p.is_dir())
    labelled = 0
    for p in data_root.iterdir():
        if not p.is_dir():
            continue
        if (p / "tpqi.json").exists() and (p / "expert_grade.json").exists():
            labelled += 1
    if labelled < CLASSIFIER_MODE_AUTOFLIP_N:
        return ReadinessReport(
            n_motors, labelled, False,
            f"need {CLASSIFIER_MODE_AUTOFLIP_N} labelled motors, have {labelled}")
    return ReadinessReport(n_motors, labelled, True,
                              "ready for logistic-regression refit")


def build_design_matrix(base_dir: Path) -> tuple[list[list[float]], list[int], list[str]]:
    """Build (X, y, feature_names) from every labelled motor.

    Returns empty (X=[], y=[]) if not yet ready — callers check readiness()
    first.  Uses only stdlib for portability; sklearn not required at this
    layer (fit happens in the operator's chosen environment).
    """
    r = readiness(base_dir)
    if not r.ready:
        return [], [], []

    feature_names = ["R_ratio", "I_ratio", "PF_steady_state",
                       "dT_t_shaft_c", "vib_ratio",
                       "cycling_drift_max_pct", "cap_delta_run_pct"]
    X: list[list[float]] = []
    y: list[int] = []
    data_root = Path(base_dir) / "data"
    for p in sorted(data_root.iterdir()):
        if not p.is_dir(): continue
        tpqi = p / "tpqi.json"; eg = p / "expert_grade.json"
        if not (tpqi.exists() and eg.exists()): continue
        try:
            td = json.loads(tpqi.read_text())
            grade = int(json.loads(eg.read_text())["grade_0_100"])
        except (ValueError, KeyError, json.JSONDecodeError):
            continue
        inp = td.get("inputs", {})
        row = [
            float(inp.get("R_ratio", 1.0)),
            float(inp.get("I_ratio", 0.0)),
            # D-87: accept BOTH new and legacy JSON key names for backward compat
            float(inp.get("PF_steady_state", inp.get("PF_coldstart", 0.0))),
            _load_dt_t2(p),
            _load_vib_ratio(p),
            _load_cycling_drift(p),
            _load_cap_delta(p),
        ]
        X.append(row)
        y.append(1 if grade >= 60 else 0)
    return X, y, feature_names


def _safe_json(p: Path) -> dict:
    try: return json.loads(p.read_text())
    except (FileNotFoundError, json.JSONDecodeError): return {}


def _load_dt_t2(motor_dir: Path) -> float:
    return float(_safe_json(motor_dir / "heating_operational.json").get("dT_t_shaft_c") or 0.0)


def _load_vib_ratio(motor_dir: Path) -> float:
    return float(_safe_json(motor_dir / "installation_test.json").get("vib_ratio") or 0.0)


def _load_cycling_drift(motor_dir: Path) -> float:
    return float(_safe_json(motor_dir / "cycling_test.json").get("max_drift_pct") or 0.0)


def _load_cap_delta(motor_dir: Path) -> float:
    return float(_safe_json(motor_dir / "nameplate.json").get("run_cap_delta_pct") or 0.0)
