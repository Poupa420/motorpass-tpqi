"""Lean · Kanban · Scrum integrations — genuine, not forced.

The point of adding these is not "sprinkle jargon", it's that the workflow the
software enforces actually *is* a Kanban board (motors flow through fixed
columns), that testing *does* happen in Scrum-style two-week sprints (per
D-07), and that the interruptions/skips *are* Lean waste that we should
categorise instead of hiding.

Every motor's summary.json gets a `methodology` block with:

    sprint_number     — auto-computed from date
    kanban_state      — QUEUE | NAMEPLATE | COLD | HOT | CORE_DONE | FULLY_DONE | VERIFIED
    waste_events      — [{step, category, note, seconds}, …]

`waste_categories` maps to the classic Lean 8-wastes (D-O-W-N-T-I-M-E)
so the final report can cite them properly.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Optional

from .config import KKTC_TZ

# Project baseline for sprint numbering. Sprints are 2 weeks. Sprint 1 starts
# on the first Monday of testing. Adjust if the field date drifts.
_SPRINT0_START = date(2026, 7, 6)          # Mon of week 1
_SPRINT_LENGTH_DAYS = 14


# ─────────────────────────────────────────────────────────────────────────────
# Kanban
# ─────────────────────────────────────────────────────────────────────────────
KANBAN_COLUMNS = (
    "QUEUE",           # motor folder exists but no nameplate.json
    "NAMEPLATE",       # nameplate.json but no raw_resistance.json
    "COLD",            # cold block partial
    "HOT",             # hot block partial
    "CORE_DONE",       # required tests all present, optional missing
    "FULLY_DONE",      # required + at least one optional
    "VERIFIED",        # Mehmet grade present
)

# WIP limit — Kanban convention: cap Work-In-Progress to keep flow smooth.
# Reasoned choice: workshop has one operator, one rig. WIP > 1 means motors
# are stalling. Set to 2 (one testing, one cooling).
WIP_LIMIT = 2


def kanban_state(folder: Path) -> str:
    """Which Kanban column does this motor sit in RIGHT NOW?"""
    def has(name: str) -> bool: return (folder / name).exists()
    if not has("nameplate.json"):     return "QUEUE"
    if not has("raw_resistance.json"): return "NAMEPLATE"
    if not has("raw_coldstart.csv"):  return "COLD"
    if not has("raw_operational.csv"): return "HOT"
    optional_done = any(has(n) for n in (
        "pi_test.json", "cycling_test.json", "installation_test.json",
        "sub_b_efficiency.json", "expert_grade.json"))
    if not optional_done: return "CORE_DONE"
    if has("expert_grade.json"): return "VERIFIED"
    return "FULLY_DONE"


# ─────────────────────────────────────────────────────────────────────────────
# Scrum sprints
# ─────────────────────────────────────────────────────────────────────────────
def sprint_number_for(d: Optional[date] = None) -> int:
    d = d or datetime.now(KKTC_TZ).date()
    delta = (d - _SPRINT0_START).days
    if delta < 0:
        return 0        # pre-project — should not happen in production
    return delta // _SPRINT_LENGTH_DAYS + 1


def sprint_range(sprint_n: int) -> tuple[date, date]:
    # Use the class method directly rather than via an instance — cleaner
    # and avoids a Python 3.13 warning on class-methods-called-on-instances.
    start = date.fromordinal(
        _SPRINT0_START.toordinal() + (sprint_n - 1) * _SPRINT_LENGTH_DAYS)
    end = date.fromordinal(start.toordinal() + _SPRINT_LENGTH_DAYS - 1)
    return start, end


# ─────────────────────────────────────────────────────────────────────────────
# Lean 8-wastes categorisation  (DOWNTIME)
# ─────────────────────────────────────────────────────────────────────────────
WASTE_CATEGORIES = {
    "D": ("Defects",           "Motor failed or rework required"),
    "O": ("Overproduction",    "Test done that isn't needed"),
    "W": ("Waiting",           "Idle time — motor cooldown, operator wait"),
    "N": ("Non-utilised skill","Manual step that a sensor could do"),
    "T": ("Transportation",    "Motor physically moved unnecessarily"),
    "I": ("Inventory",         "Motor sat in queue too long"),
    "M": ("Motion",            "Excess operator movement between rig and shelf"),
    "E": ("Extra-processing",  "Re-test because of bad data"),
}





# ─────────────────────────────────────────────────────────────────────────────
# Attach to summary.json  (called by TestScreen._finish)
# ─────────────────────────────────────────────────────────────────────────────
def methodology_block(folder: Path) -> dict:
    """The dict TestScreen.summary_json.methodology gets set to."""
    now = datetime.now(KKTC_TZ)
    sn = sprint_number_for(now.date())
    s_start, s_end = sprint_range(sn)
    return {
        "sprint_number": sn,
        "sprint_start":  s_start.isoformat(),
        "sprint_end":    s_end.isoformat(),
        "sprint_length_days": _SPRINT_LENGTH_DAYS,
        "kanban_state":  kanban_state(folder),
        "kanban_wip_limit": WIP_LIMIT,
        "lean_waste_taxonomy": "DOWNTIME (8 wastes, Womack/Jones)",
        "computed_at":   now.isoformat(timespec="seconds"),
    }
