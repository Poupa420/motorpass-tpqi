# Methodology — Lean · Kanban · Scrum applied to the ENGI401 TPQI study

Three methodologies are woven into the software and the workflow. Not because they're buzzwords for a CV, but because the work naturally fits their shape. Each one is honest — call out where it fits, call out where it wouldn't.

## Kanban — visualising motor flow

**Why it fits:** Every motor that enters the workshop moves through a fixed sequence of states before it becomes analysable data. That's a Kanban board by definition — states-as-columns, work-items-as-cards, flow constraints.

**Columns the software recognises** (see `app/methodology.py::kanban_state`):

| Column | Meaning |
|---|---|
| `QUEUE` | Motor arrived, folder exists, no nameplate yet |
| `NAMEPLATE` | Nameplate filled, resistance not started |
| `COLD` | Cold block in progress (resistance done, cold-PF not) |
| `HOT` | Hot block in progress (operational not done) |
| `CORE_DONE` | 4 required tests all present, no optional yet |
| `FULLY_DONE` | Required + at least one optional (PI / cycling / installation / Sub-B) |
| `VERIFIED` | Mehmet's expert grade added — sign-off complete |

**WIP limit = 2.** One motor testing, at most one cooling. Anything higher and the operator is context-switching (Muri — Lean waste). The software tracks it but does not enforce — the operator can override with a note.

**Where Kanban would NOT fit:** the analysis phase after all motors are tested. That's individual work, not a flow. So the software doesn't pretend it does.

## Scrum — sprints for the testing campaign

**Why it fits:** Per D-07 the testing campaign runs in **2-week sprints**, not one end-of-project batch. Each sprint has a target (~10 motors), a review at the end (sanity-check the accumulating dataset), a retrospective (what slowed us down), and a plan for the next sprint. That's Scrum.

**How the software supports it:**

- `app/methodology.py::sprint_number_for(date)` returns the current sprint number from a fixed anchor (Monday 2026-07-06 = Sprint 1).
- Every motor's `summary.json` gets `methodology.sprint_number` embedded automatically.
- The welcome screen shows "Sprint N · X motors this sprint" (added in this pass).
- Cross-sprint analysis in Data Review groups motors by sprint so trends are visible.

**Where Scrum would NOT fit:** the software build itself. That was a solo project with a fixed target, no cross-functional team, no daily standup. Calling that "Scrum" would be false. So it's flagged as Kanban-for-development instead.

## Lean — DOWNTIME waste tracking

**Why it fits:** Every interrupted motor, every operator wait, every re-test because of bad data is a Lean waste. The 8-waste taxonomy (DOWNTIME) gives us a common vocabulary to log them.

**The 8 wastes as the software categorises them:**

| Letter | Waste | Example in this workflow |
|---|---|---|
| **D** | Defects | Motor failed test — bad rewind |
| **O** | Overproduction | Test run that turned out unnecessary |
| **W** | Waiting | Cooldown between cold and hot blocks |
| **N** | Non-utilised skill | Operator doing manual R when INA226 is available |
| **T** | Transportation | Motor moved between benches |
| **I** | Inventory | Motor sat in queue > 24 h |
| **M** | Motion | Operator walking between rig and shelf |
| **E** | Extra-processing | Re-test after bad sensor read |

Logged to `waste_log.csv` at the workshop root (columns: `ts, motor, step, category, seconds, note`). The retrospective at the end of each sprint reads that CSV.

**Where Lean would NOT fit:** the science itself. TPQI, PI, cycling — those are engineering methods, not Lean. Lean is about the *workflow* we run them in.

## Bottom line for the report + LinkedIn

- **Kanban** — genuine, drives the workflow enforcement in the software.
- **Scrum** — genuine, drives how the 100-motor target is broken into sprints per D-07.
- **Lean** — genuine, drives the waste-log CSV and each sprint's retrospective.

All three are wired to the actual code — not decoration. The code proves it.

**One-line CV bullet:** *"Ran a 100-motor rotating-equipment diagnostic study using a Kanban board (7 states, WIP-limited) for workflow, 2-week Scrum sprints for pacing, and Lean DOWNTIME categorisation for retrospective — implemented in Python + PyQt6 with a real-time sensor stack."*
