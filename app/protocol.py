"""D-188: the mandatory test protocol — ONE owner (R6) for the ordered step
list, completion, operator skips and the TPQI band status.

Every step the three 2026-10-24 motors went through is required for every
new motor. D-201: the tachometer step (D-24/D-188) is removed — the rig has
no tachometer (equipment freeze 2026-11-14), so a step that can never be
done must not hold every motor at PROVISIONAL. A step is "done" when its saved artefact exists, "skipped" only
with an operator-typed reason (skips.json, printed on the report), otherwise
"missing". The TPQI band is FINAL only when no step is missing or skipped;
otherwise it is issued as "PROVISIONAL — INCOMPLETE — <step> skipped:
<reason>; <step> missing".
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable

from .config import KKTC_TZ


def _has(name: str) -> Callable:
    return lambda mf: (mf.base / name).exists()


@dataclass(frozen=True)
class ProtocolStep:
    key: str
    label: str
    done: Callable
    pump_only: bool = False
    since: date | None = None     # D-217: required only for motors first tested on/after this date


PROTOCOL: tuple[ProtocolStep, ...] = (
    ProtocolStep("nameplate", "Nameplate", _has("nameplate.json")),
    ProtocolStep("inspection", "Pre-test inspection", _has("inspection.json")),
    ProtocolStep("expert_grade", "Expert blind grade", _has("expert_grade.json")),
    ProtocolStep("resistance", "Cold winding resistance", _has("raw_resistance.json")),
    ProtocolStep("coldstart_pf", "Cold-start PF", _has("raw_coldstart.csv")),
    ProtocolStep("megger", "Megger 1 + 3 min", _has("pi_test.json")),
    ProtocolStep("noload", "No-load run", _has("raw_noload.csv")),
    ProtocolStep("operational", "Operational run", _has("raw_operational.csv")),
    ProtocolStep("cycling", "Cycling 3×", _has("cycling_test.json")),
    ProtocolStep("installation", "Sub-D bolted / finger-tight", _has("installation_test.json")),
    ProtocolStep("pump", "Pump bar + A (pump fitted)", _has("pump_condition.json"), pump_only=True),
    # D-217 (energy-loss attribution): new motors only — #1–#3 keep their recorded FINAL band
    ProtocolStep("noload_sweep", "Variac no-load sweep", _has("noload_sweep.json"), since=date(2026, 11, 18)),
    ProtocolStep("coastdown", "Coast-down (scripts/coastdown_report.py)", _has("coastdown.json"),
                 since=date(2026, 11, 18)),
)
_KEYS = {s.key for s in PROTOCOL}


def _skips(mf) -> dict:
    try:
        return json.loads((mf.base / "skips.json").read_text())
    except (OSError, ValueError):
        return {}


def record_skip(mf, key: str, reason: str) -> bool:
    """Record an operator skip. No reason (blank) ⇒ not a skip (False)."""
    reason = (reason or "").strip()
    if key not in _KEYS or not reason:
        return False
    sk = _skips(mf)
    sk[key] = {"reason": reason, "dated": datetime.now(KKTC_TZ).isoformat(timespec="seconds")}
    (mf.base / "skips.json").write_text(json.dumps(sk, indent=2))
    return True


def _first_test_date(mf) -> date | None:
    mid = getattr(mf, "mid", None)
    try:
        return date(mid.year, mid.month, mid.day)
    except (AttributeError, TypeError, ValueError):
        return None


def step_report(mf, has_pump: bool) -> dict:
    """{key: {"label", "state": done|skipped|missing, "reason"?}} in protocol order."""
    sk = _skips(mf)
    out = {}
    d0 = _first_test_date(mf)
    for s in PROTOCOL:
        if s.pump_only and not has_pump:
            continue
        if s.since is not None and (d0 is None or d0 < s.since):
            continue
        if s.done(mf):
            out[s.key] = {"label": s.label, "state": "done"}
        elif s.key in sk:
            out[s.key] = {"label": s.label, "state": "skipped", "reason": sk[s.key]["reason"]}
        else:
            out[s.key] = {"label": s.label, "state": "missing"}
    return out


def is_complete(mf, has_pump: bool) -> bool:
    return all(v["state"] == "done" for v in step_report(mf, has_pump).values())


def band_status(mf, has_pump: bool) -> str:
    rep = step_report(mf, has_pump)
    gaps = [f"{k} skipped: {v['reason']}" if v["state"] == "skipped" else f"{k} missing"
            for k, v in rep.items() if v["state"] != "done"]
    if not gaps:
        return "FINAL — every protocol step done"
    return "PROVISIONAL — INCOMPLETE — " + "; ".join(gaps)
