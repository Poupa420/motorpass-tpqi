# Operator manual — TPQI Diagnostic Station

For the workshop tech using this on a real motor.
The software walks you through everything below — this is just a reference.

## What you need on the bench
- The rig with all sensors wired in (see `WIRING_GUIDE.html`).
- A rewound single-phase pump motor to test.
- Your multimeter (backup — INA226 does automated R measurement if wired).
- Your workshop LCR / capacitance meter (for run-cap measured value).
- The motor's factory nameplate.
- A vernier caliper (for the wire gauge).
- The **Meco-G megohmmeter** (for the optional PI test).

## Time per motor (typical)

| Test flow                                        | Time  |
|---                                               |---    |
| Fast screen — no PI, no cycling, no pump         | ~10 min |
| Middle path — cycling but no PI, pump if present | ~14–15 min |
| Full workup — PI + cycling + pump + Sub-B        | ~27 min |

The welcome screen shows a live tally so you can watch throughput accumulate.

## What one test cycle looks like

```
1. START on the welcome screen.  (Live tally shows how many motors you've done today.)
2. Enter the Motor ID  (today's date + a number, e.g. 09072026#1).
3. Answer "does this motor come with a pump?"  YES / NO.
4. Fill in the nameplate form (a photo of the plate on your phone helps).
      Two capacitor fields:
        - Run capacitor (nameplate)  → what the cap is stamped as.
        - Run capacitor (measured)   → your LCR / multimeter reading of the actual cap.
      A big delta between the two = degraded capacitor (later analysis).
      Tick "arrived cold from shelf" if it did — skips the 15 min rest wait.
5. The 3-panel test screen opens. Follow the orders in the middle.
      COLD BLOCK — do these while the motor is still cold:
         (a) Multimeter the winding resistance, type the value.
         (b) Cold-start power factor — press ENERGISE when told, unplug when told.
         (c) Polarisation Index (optional) — Meco-G megohmmeter, 500 V DC.
             Software prompts to DISCONNECT sensors first, then times R@1min + R@10min.
      HOT BLOCK — motor is now hot:
         (d) No-load run — motor uncoupled from the pump.
         (e) Operational run — 3–5 minutes.
         (f) Pump run (if motor has a pump) — TWO states only:
                CLOSED (dead-head, 20 s), then OPEN (free flow, 30 s).
                Software prompts you to type bar_closed and bar_open.
         (g) Sub-B efficiency — auto-computed from the pump data. Review + Continue.
6. Optionally add Mehmet's grade (LOW / MED / HIGH + a note).
7. Motor is finalised. TPQI + PI + η all in the summary.
```

## The stopwatch and the plug/unplug orders

The middle panel is the operator’s single source of truth. It says one of three things:

| Panel says | You do |
|---|---|
| **⚡  ENERGISE the motor NOW** (yellow background) | Turn the workshop switch ON. |
| **🔌  UNPLUG the motor now** (green background) | Turn the workshop switch OFF. |
| **⚠  <warning message>** (red background) | Something is wrong — read it and act. Common ones: motor too hot, no motor current, dead-head over 30 s. |

You never guess when to switch the motor on or off. The software tells you.

## The cold gate — why the app sometimes refuses to start a cold test

The cold-start power factor test only makes sense if the motor is at ambient temperature.
The app checks two things automatically:

1. **Sensor gate:** the hottest thermocouple must be within +20 °C of the ambient DHT22 reading.
2. **Rest timer:** the motor must have been OFF for at least 15 minutes.

If either fails, the app tells you exactly how much longer to wait.
You *also* click a "yes, motor has been off a long time" confirmation.
If any of the three is not satisfied, the test refuses to start — this is the whole point of the software.

## PAUSE vs EMERGENCY STOP

- **PAUSE** is safe: save everything, unplug, come back later. If you were mid cold-block, the cold gate re-validates when you resume — you can't accidentally record a hot cold-start PF.
- **EMERGENCY STOP** is for "something is wrong right now." It saves whatever data is buffered, marks the motor as interrupted, and stops. **The physical wall switch is still your real power kill — the software E-stop does not cut mains.** Hit the wall switch first, then click E-stop to save the data.

## What TPQI actually is

A 0–100 score for a **rewind quality** — how well this motor has been rewound compared to what the manufacturer nameplate says it should be.

- **HIGH (71–100):** rewound to spec. Give this motor a clean bill of health.
- **MED (41–70):** rewound but with a compromise. Note it, monitor it in service.
- **LOW (0–40):** substandard rewind. The most common cause is undersized copper wire — you can *prove* it by comparing the caliper wire-gauge reading to the nameplate.

**The veto rule:** if any of the three sub-scores (S_Ra, S_Ic, S_PF) is under 20, the total is capped at LOW regardless of what the other two say. One badly failing proxy is enough.

## What the calibration section does (do it once a week)

- **CT + clamp cross-check** — enter the loop count (7 or 8) you actually used on the PZEM donut, and a reading from your clamp meter at some load. The app records this and updates the correction curve.
- ~~Hall RPM vs handheld tachometer~~ — removed: the Hall sensor is gone (D-78) and the rig has no tachometer (D-201).
- **MPU zero** — rig at rest for 5 s → should show ~0 g. Then tap the rig — should spike then return.
- **Thermocouple agreement** — put all three probes on the same warm object, they should read within ~1 °C of each other.

The right panel shows the calibration date. If it's over 7 days old, it goes amber "calibration due."

## The megohmmeter (Meco-G) — PI test protocol

The workshop's **Meco-G 1000 V insulation-resistance tester** is used for the Polarisation Index (PI) sub-study. **500 V DC will destroy any sensor that touches the motor housing.** The software walks you through the disconnect, but the short version is:

1. Kill mains at the workshop switch.
2. Unclip the three K-thermocouple probes from the housing — leave the MAX6675 boards on the Arduino, only the probe tips move.
3. Unplug the PZEM AC leads at the motor terminal block.
4. MPU6050s stay bolted (mechanical only).
5. Clip the Meco-G to the winding terminals. Set 500 V.
6. Press TEST when the software says "start countdown". Read the meter at 1 min and again at 10 min when it prompts.
7. Release TEST, wait 30 s to discharge, unclip.
8. Reconnect thermocouples + PZEM. Click "PI complete" in the app.

The software calculates PI = R@10min ÷ R@1min and gives you the IEEE 43-2013 verdict (dangerous / questionable / good / excellent).

## Cycling test — starting-fingerprint drift (optional)

Between the operational run and the pump run the app offers an optional 3-cycle test that mimics a real household float-switch duty cycle. **Skip it for a quick screen; run it when you want to know if the starting circuit is aging.**

Each cycle: 30 s ON, 30 s OFF. The app auto-times both phases and captures:

- **Inrush current** (first 200 ms of ON) — how hard the motor hits the mains at start.
- **Starting PF at t ≈ 5 s** — same target as the cold-PF sub-score, taken cold-ish each cycle.
- **Steady current** at the tail — what the motor settles to.

The verdict compares cycles 1, 2, 3:

- **CONSISTENT (< 5 % drift):** starting circuit healthy.
- **BORDERLINE (5–15 %):** slight drift — starting capacitor may be aging.
- **DEGRADED (> 15 %):** starting capacitor weak, shorted starting-winding turns, or bearing wear. Flag for inspection.

Adds ~4 min to a test cycle. **Offered on every motor** (HIGH, MED, LOW) — even LOW motors contribute drift data to the master dataset. Skippable at one click.

## Sub-Study B — pump-hydraulic efficiency (2-state)

For motors with a pump, the app runs a two-state pump routine right after the operational run:

- Phase 1 (20 s): **valve CLOSED**. Read the workshop bar gauge and type the closed bar (usually ~6 bar). 30 s hard cap — the app auto-advances.
- Phase 2 (30 s): **valve OPEN fully**. Read the bar gauge (usually 1–3 bar). Auto-advances after the window.
- App computes η = P_hydraulic / P_in and shows it. Every motor with a pump gets an efficiency data point in the master dataset.

## Where the data lives

Default location is **your Desktop → `TPQI_Data/`**. You can override at launch with `--data-dir "D:/somewhere"`.

```
Desktop/TPQI_Data/
├── raw/                           ← every serial line, gzipped by day
│   ├── 20260709.csv
│   ├── 20260709_vib.csv
│   └── rejected.log
├── calibration/                   ← one JSON per calibration event
│   └── ct_20260709_1030.json
└── data/                          ← one folder per motor
    └── 09072026#1/
        ├── nameplate.json
        ├── raw_resistance.json
        ├── raw_coldstart.csv
        ├── raw_noload.csv
        ├── raw_operational.csv
        ├── raw_pump.csv           (only if pump=YES)
        ├── pi_test.json           (if PI ran)
        ├── sub_b_efficiency.json  (if Sub-B ran)
        ├── expert_grade.json      (if Mehmet graded it)
        ├── tpqi.json              ← the final score
        ├── summary.json
        └── session_log.txt        ← every action + KKTC time
```

`tpqi.json` is the answer to "what did this motor score." Everything else is the receipt.
