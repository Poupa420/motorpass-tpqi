# Power Budget — USB only (no external adapter ordered)

> **Verdict: works on USB alone.** ~150 mA typical / ~300 mA peak from the laptop USB port. USB 2.0 delivers 500 mA, USB 3.0 delivers 900 mA — either way you have headroom.

Per the actual Hepsiburada order 4658875884 (delivered 2026-06-16), no 12 V DC wall adapter was ordered. The Arduino Mega 2560 R3 (Robotistan clone, CH340 USB chip) is powered by the same USB-B cable that carries data to the laptop.

## Current draw per module (what's actually on the rig)

| Module | Rail | Typical | Peak | Notes |
|---|---|---:|---:|---|
| Arduino Mega 2560 R3 CH340 | 5 V | 90 mA | 200 mA | On-board regulator + LEDs |
| PZEM-004T v3 (logic side) | 5 V | 5 mA | 10 mA | Mains side has its own supply |
| MPU6050 × 2 (0x68 + 0x69) | 3.3 V | 8 mA | 10 mA | Via Mega's on-board 3.3 V rail |
| **MAX6675 × 3** | 5 V | 4 mA | 8 mA | ~1.3 mA each per Adafruit datasheet |
| A3144 Hall | 5 V | 5 mA | 8 mA | Open-collector |
| YF-S201 flow | 5 V | 15 mA | 30 mA | Pulses when spinning |
| DHT22 (AM2302) | 5 V | 1 mA | 2 mA | |
| MAX9814 mic | 5 V | 3 mA | 5 mA | |
| Wiring + LEDs + margin | | 15 mA | 25 mA | |
| **TOTAL** | | **~146 mA** | **~298 mA** | |

## Verdict

- **USB 2.0 (500 mA):** ~200 mA headroom. Fine.
- **USB 3.0 (900 mA):** ~600 mA headroom. Very safe.
- Even at peak, ~298 mA is below every laptop USB port's rated output.

## What we're NOT wiring (bought but unused)

Purchased in the same order but left on the shelf for the current TPQI/PI/Cycling/Sub-B flow:

- **DS3231 RTC** — I²C 0x68 collides with the leg MPU6050 at 0x68. PC KKTC anchor replaces it.
- **INA226** — automated DC winding-R measurement not needed (operator uses multimeter per deviations).
- **SSR-25DA** — automated motor switching not needed (operator uses the workshop panel variac).
- **5 V single-channel relay** — same reason as SSR.
- **2nd MB-102 breadboard** — kept as spare.
- **Spare A3144 Hall** — kept as spare.
- **Spare neodymium magnets** (3 of the 4) — kept as spare, one is bonded to the shaft.

## Optional future upgrade

If you decide to add a 12 V DC adapter later (any 2.1 mm centre-positive barrel, 7–12 V, 1 A+), plug it into the Arduino's DC jack. The Mega auto-selects the barrel over USB. USB then carries only data. Zero code or wiring change required — swap in whenever convenient.
