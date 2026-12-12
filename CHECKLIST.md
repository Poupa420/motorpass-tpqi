> **SUPERSEDED 2026-12-02 (D-230): use `CHECKLIST_v2.md`.** The owner has ruled out the before/after rewind pair and the new-twin test. This file is kept for history only.

# TPQI — SHOP-DAY CHECKLIST (print this)

The only command anywhere in this sheet: open a terminal in the `engi401_tpqi` folder, type **`./tpqi.sh`**, then type a menu number. Everything else is a button in the app.
Technical reference (for questions, not for the day): `project_context/WORKSHOP_DAY_FINAL.md`.

## ★ PRIORITY #1 — the one result that matters most

**Get a BEFORE / AFTER pair.** Find a motor that still runs before the shop repairs it. Test it in the morning (BEFORE), ask the shop to rewind it during the day, and test it again in the afternoon (AFTER). Or: get a **NEW motor of the same model from stock** and test it next to a rewound one. Either one turns the bench into a real rewind-quality result. Without it, we only have floors on three motors.

## SAFETY — EVERY MOTOR, EVERY TIME

- **MOTOR UNCOUPLED** — no pump, no load on the shaft.
- **NEVER ABOVE MAINS** — variac set to the ceiling the app shows, before you press Start.
- **NEVER A LOCKED SHAFT** — the shaft must turn freely by hand.
- **UNPLUG BEFORE TOUCHING** — the app's OFF (SSR) is NOT isolation.
- **DISCHARGE EVERY CAPACITOR** before touching it.
- A red **SAFETY TRIP** banner means the app switched the motor off. Check the motor, then press *Reset trip*.

---

## 1. Night before, at home — about 30 min

- [ ] **Rig, laptop, both USB cables, kettle on the table** — 5 min — *why: the home test needs the real rig.*
- [ ] **`./tpqi.sh` → 1 (Home test)** — 2 min smoke test. You should see `Smoke test PASSED`. *Why: proves the firmware, meter, relay and watchdog.*
- [ ] **Kettle trip test** (the screen tells you each step) — 10 min. You should see: the kettle runs ~1 s, a red **SAFETY TRIP**, Start refused, *Reset trip* clears it. *Why: proves the motor protection works before it touches a customer motor.*
- [ ] **Pack** — 5 min:
  - rig, laptop + charger, 2 USB cables;
  - multimeter, clamp meter, megger;
  - kettle; 1–2 motor run capacitors (16–30 µF, ≥ 400 V);
  - USB stick; this printed sheet; pen; phone for photos.

## 2. Arrive at the shop — about 40 min

- [ ] **Set up the rig, laptop, cables; mains through the RCD and MCB** — 15 min.
- [ ] **`./tpqi.sh` → 2 (Start shop day)** — 1 min. You should see two **OK** lines (rig cable, meter cable).
- [ ] **Multimeter on the wall socket: write the mains voltage on sheet B** — 2 min. *Why: the variac must never go above this.*
- [ ] **Calibration ▾ → Meter phase check (run capacitor)**, with NO motor open — 10 min. Plug ONLY the capacitor into the motor socket, then Switch ON → 10 s → Read meter now → Switch OFF → **discharge it** → type the µF → **Check**.
  - You should see **PASS**, plus a list of which motors stay in the packet.
  - **REDO** means the wrong capacitor or a bad reading; try the other capacitor.
  - *Why: the court asked for this first; it decides whether motors #1 and #2 can be shown to KIB-TEK.*
- [ ] **Calibration ▾ → CT calibration (kettle + clamp meter)** — 10 min. You should see the green **CAL OK** banner. *Why: proves the meter's gain at PF ≈ 1.*
- [ ] **Ask the shop: which motor today still runs BEFORE repair? Is a new same-model motor in stock?** — 2 min. *Why: Priority #1.*

## 3. Per motor — about 80 min each (sweep included)

| Step | App button | You should see | Why | Time |
|---|---|---|---|---|
| [ ] Motor ID | *Start* → type ID (today's date #N) | "What is this motor?" box → pick *new* / *AFTER-REWIND of …* / *twin of …* / *retest of …* | links before/after automatically | 1 min |
| [ ] Nameplate + photo | nameplate form | **Rated current filled** (the app refuses to start without it) | over-current protection needs it | 5 min |
| [ ] Inspection + topology | inspection form | cap-start / cap-start-cap-run / PSC chosen | decides how copper loss is counted | 3 min |
| [ ] Expert grade (blind) | expert-grade form | Mehmet Ertuğrul grades BEFORE seeing any number | independent check | 2 min |
| [ ] Cold R | cold-R step | value + probe temperature saved (motor cold ≥ 2 h, UNPLUGGED) | the base of every loss figure | 5 min |
| [ ] Cold-start PF | Start | PF captured, motor stops by itself | start health | 3 min |
| [ ] Megger 1 + 3 min | megger step | two MΩ values saved | insulation gate | 6 min |
| [ ] No-load run | Start | stops by itself after steady current; **hands off 30 s after it stops** | loss + coast-down | 4 min |
| [ ] Cap-run / PSC only: clamp main lead and aux lead | Ctrl+R (clamp reading) | two currents on sheet B | aux-winding copper | 2 min |
| [ ] Operational run | Start | runs and stops by itself; hands off 30 s | repeat of the loss | 6 min |
| [ ] Cycling 3× | Start | 3 on/off cycles | drift check | 5 min |
| [ ] Sub-D bolted / finger-tight | Start | two vibration readings | installation sensitivity | 6 min |
| [ ] **Variac sweep** | toolbar *No-load sweep* | type the wall voltage → set the variac to the CEILING shown → Start each step, turning the variac DOWN; it stops by itself | splits friction from core loss | 20 min |
| [ ] **Hot R right after the sweep** | in the sweep window | **UNPLUG** → multimeter R → type R + seconds → *Fit + save* | strict-bound temperature | 3 min |
| [ ] Customer hours | *Shop day ▾ → Energy inputs* | hours/day, months, who said it | energy = watts × hours | 2 min |
| [ ] Before/after pair or twin done? | *Shop day ▾ → Set rewind reference* | verdict text (EQUIVALENT / INCONCLUSIVE / DEGRADED) | the rewind result | 2 min |
| [ ] Uncouple / swap motor | — | — | — | 10 min |

## 4. Full-day schedule (8 h)

| Time | What |
|---|---|
| 08:00–08:40 | Arrive, set up, phase check, kettle |
| 08:40–10:00 | Motor A **BEFORE** (the one the shop will rewind today) |
| 10:00–11:20 | Motor B (new same-model twin from stock, or a new customer motor) |
| 11:20–12:00 | Motors 24102026#1–#3 if here: **second-day cold R only** (5 min each) |
| 12:00–12:30 | Lunch |
| 12:30–13:50 | Motor C (new) |
| 13:50–15:10 | Motor A **AFTER** rewind (if the shop finished it) |
| 15:10–15:40 | Seeded-fault run (optional, see below) |
| 15:40–16:00 | Before you leave |

**About 4 full motors fit in a day.**
- **Drop first, in this order:**
  1. the 30-min thermal run (optional anyway);
  2. the seeded fault;
  3. cycling;
  4. Sub-D;
  5. the sweep on the third and fourth motors.
- **Never drop:** the phase check, the BEFORE/AFTER pair or twin, the sweep on the pair.

**Seeded fault (optional):** in the app use *Shop day ▾ → Seeded-fault result*. Type the motor's no-load current and it gives the wire plan.
- **If it says more than 20 m, SKIP it.** That is the case for small motors (about 2 A, which needs about 60 m).
- A wire left **on its reel** is not used: the reel adds inductance and traps the heat (about 20 W for minutes), so lay the wire in loose loops in free air.
- For a large motor (about 9 A) it is about 14 m of 1.1 mm wire, which is fine.

## 5. Before you leave — about 20 min

- [ ] *Shop day ▾ → Energy inputs*: **shop rewinds per year** + who said it; **TL/USD** + date + where from — 3 min.
- [ ] Every motor: the app shows its folder saved; photos taken — 5 min.
- [ ] **Copy the whole `Desktop/TPQI_Data` folder to the USB stick** — 5 min. *Why: the data cannot be redone.*
- [ ] Every capacitor discharged, every motor unplugged, the rig unplugged — 5 min.

## 6. Back home — about 15 min

- [ ] **`./tpqi.sh` → 3 (After shop day)** — 5 min. It builds the coast-down, the energy figures, the before/after line ("rewind changed losses by … W") and every chart. The chart page opens by itself.
- [ ] Look for **REDO**, **INSUFFICIENT DATA** or **NOT DONE** in the chart page and write down which ones — 10 min.
- [ ] Do not send the endorsement brief until the phase check is PASS and the brief is updated (it says HOLD at the top).

---

## PAPER DATA SHEET (one per motor — the app records too; paper is the backup)

**A. Motor** — ID: ______ What is it: new / BEFORE / AFTER of ____ / twin of ____ / retest of ____
Make, kW, V, **I_N** (rated current), class, topology: ____________________ Expert grade (blind): HIGH / MED / LOW
Customer: ____ h/day, ____ months/yr (who said it: ______)

**B. Cold block** — mains at the wall: ______ V at __:__

| Reading | Value | Time | Probe °C |
|---|---|---|---|
| Cold R main (Ω) | | | |
| Cold R aux (Ω), if reachable | | | |
| Megger 1 min / 3 min (MΩ) | | | |
| No-load clamp: main lead A / aux lead A | | | |

**C. Variac sweep** — ceiling ______ V

| # | Target V | V | I (A) | P (W) | T max °C | steady? |
|---|---|---|---|---|---|---|
| 1 | ceiling | | | | | |
| 2 | | | | | | |
| 3 | | | | | | |
| 4 | | | | | | |
| 5 | | | | | | |
| 6 | | | | | | |
| 7 | | | | | | |
| 8 | | | | | | |
| 9 | | | | | | |
| 10 | | | | | | |
| 11 | | | | | | |
| 12 | | | | | | |
| 13 | | | | | | |
| 14 | | | | | | |
| 15 | 80 | | | | | |

Hot R after the sweep: ______ Ω, ______ s after switch-off (UNPLUGGED)

**D. Meter checks (once per day)**

| Check | V | A | W | PF | Result |
|---|---|---|---|---|---|
| Run capacitor ____ µF alone | | | | | PASS / REDO |
| Kettle (clamp A: ____) | | | | | |

**E. Coast-down** (hands off 30 s after each stop): no-load ☐ operational ☐ cycling ☐ end of sweep ☐

**F. Seeded fault** — wire Ø ____ mm, ____ m, ΔR ____ Ω; normal run folder ______, wire run folder ______

**G. Shop (once)** — rewinds per year ______ (who: ______); TL per USD ______ (date, where: ______)
