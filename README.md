# MotorPass / TPQI: low-cost test bench and motor records for rewound single-phase motors

This is a final-year Mechanical Engineering capstone (ENGI401, Cyprus International University), built with **HASTEKNİK BOBİNAJ**, a pump-motor rewinding workshop in North Cyprus.

It has two parts:
- **TPQI test bench software:** a PyQt6 desktop program that drives a low-cost multi-sensor bench and runs a fixed, fully logged test procedure on rewound single-phase pump motors (0.37–3 kW, 230 V). The motors run **uncoupled**.
- **MotorPass:** permanent motor IDs on QR stickers, plus a portable, tamper-evident **motor card** file. Each new test is compared only with that motor's own history, and an engineering PDF report is produced. MotorPass works offline.

## Honest status (December 2026)

**Tested on hardware:** three rewound motors, uncoupled, on 24 Oct 2026. A second test day is planned for 13 Dec 2026.

**What the bench establishes:**
- within-session repeatability of input power, about 13× smaller than the motor-to-motor spread;
- insulation resistance;
- uncoupled input power;
- voltage–current saturation screening;
- an aliasing-aware view of the vibration (most of it is the 100 Hz magnetic force).

**What it does NOT establish:** efficiency, in-service losses, rewind quality, or fault diagnosis. The sample is n = 3.

**Not validated on hardware yet:** the automatic over-current cut-off (validated in software only) and the meter phase check.

**The station design** (cabinet bench with an interlocked hood) exists as CAD and simulation only. It is not built or tested, and it lives outside this repository.

## Hardware (existing equipment only)

| Component | Detail |
|---|---|
| Controller | Arduino Mega 2560 (firmware in `firmware/engi401_rig/`) |
| Power meter | PZEM-004T v3 on its own USB-TTL cable, with a 9-turn current loop |
| Temperature | 3 × MAX6675 K-type thermocouples |
| Vibration | 1 × MPU6050 accelerometer (about 99 Hz sampling) |
| Motor switching | SSR on a heatsink, behind an RCD, MCB and E-stop. The SSR is a software switch, **not isolation** |
| Hand instruments | Multimeter, clamp meter, 1000 V insulation tester, variac |

## Software

| Path | What it is |
|---|---|
| `app/` | Test program (`python -m app.main --port … --pzem-port … --data-dir …`): procedure, logging, calibration, variac no-load sweep, latching software cut-off |
| `app/workshop/` | **MotorPass Workshop**: a 9-step large-type operator front door (identify motor → instruments → test → results → compare → report → card) |
| `tpqi_cards/` | Motor IDs (Crockford base-32 + check character), card file with a SHA-256 hash chain, card store, comparison gate, QR stickers |
| `tpqi_reports/` | Data inventory, justified figures, ReportLab PDF reports |
| `scripts/` | Smoke test, reports, validation bundle |
| `tests/` | pytest suite: 1164 tests |

**Start everything** through the launcher:

```bash
./tpqi.sh      # 1 home test · 2 shop day · 3 reports · 4 tests · 5 install · 6 MotorPass Workshop
```

**MotorPass without the rig** (view recorded tests, cards and reports):

```bash
.venv/bin/python -m app.workshop --data-dir /path/to/data_folder
```

## Engineering rules the code enforces

- Single-phase only.
- Never above measured mains voltage, never a locked shaft, uncoupled only.
- An unmeasured value is stored as `null` with a reason, never as 0.
- No pass/fail band without a published standard.
- No efficiency figures.

Every design change is logged with its reason (deviations D-01 … D-236, kept with the project documents).

## Author

Student project: ENGI401 capstone, Mechanical Engineering, Cyprus International University (2026), in collaboration with HASTEKNİK BOBİNAJ (North Cyprus).

Development assisted by Claude (Anthropic).
