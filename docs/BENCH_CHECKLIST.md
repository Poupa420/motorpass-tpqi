# TPQI Bench Checklist — one page, print & tape to the rig

_D-119 · firmware 2026-10-23 D119 · app 2026-10-23_

---

## 1. Startup (in this order)

```bash
cd "/home/alpha/Claude/Projects/CAPSTONE & CAREER/engi401_tpqi"
source .venv/bin/activate
python -m app.main --port /dev/ttyUSB0 --pzem-port /dev/ttyUSB1
```

If your Arduino is on a different port: `ls /dev/ttyUSB* /dev/ttyACM*`.

**Before every session** — run the hardware smoke test:
```bash
"$PY" scripts/hardware_smoke_test.py --port /dev/ttyUSB0 --pzem-port /dev/ttyUSB1 --toggle-ssr --expect-load
```
Must end **RESULT: PASS** (exit 0). Every FAIL prints a `CHECK:` line naming what
to inspect physically — fix it before starting a motor (D-116).

---

## 2. Healthy firmware banner (look for these lines)

```
FIRMWARE_BUILD 2026-10-23 D119
FIRMWARE_CAPS  DLPF_CONTINUOUS=44Hz DLPF_BURST=94Hz FLOW=off AGES=on
Found device at 0x68              ← MPU on I2C
MPU DLPF set to mode 3 (44 Hz bandwidth for 100 Hz stream)
# ENGI401 rig ready @ 250000 baud
```

If the build stamp shows an older date, **re-flash**:
```bash
arduino-cli compile --fqbn arduino:avr:mega firmware/engi401_rig/engi401_rig.ino
arduino-cli upload  --fqbn arduino:avr:mega --port /dev/ttyUSB0 \
    firmware/engi401_rig/engi401_rig.ino
```

---

## 3. Sensor tile colours — glance to know

Each tile now shows a small dot under the value:

| Badge | Meaning | What to do |
|---|---|---|
| **● 0.3 s** _(green)_    | fresh, <1 s old               | nothing — normal |
| **● 1.4 s slow** _(amber)_ | 1-3 s old                   | note it; PZEM Modbus fell behind |
| **● 4.2 s STALE** _(red, tile dim)_ | > 3 s old         | **STOP**. The register hasn't updated. Check PZEM wiring / SSR state |
| **● never** _(grey, tile dim)_ | never read since boot     | motor not energised, OR PZEM Modbus dead — verify SSR, then re-flash |

Only V/I/P/PF/HZ carry per-field ages. Temperature/DHT/vibration tiles refresh every tick — no badge.

---

## 4. Test order (state machine progression)

1. **Nameplate** — enter/verify motor data (voltage, rated I, class, kW)
2. **Inspection dialog** — the pre-test operator questionnaire (mandatory)
3. **Cold resistance** — cold winding R with Meco-G
4. **Polarisation Index (PI)** — 1 min & 10 min insulation R at 500 V (or 1000 V for ≥ 0.75 kW)
5. **Cold-start PF** — power on cold motor, capture PF at the 5-second-post-current-onset anchor
6. **No-load** — full voltage, no load. Auto-stops at steady I_NL (or 60 s hard cap)
7. **No-load V² sweep wizard** — 5 voltage steps → friction & windage loss
8. **Operational** — normal running condition, capture PF and thermal steady state
9. **Cooling wizard (Sub-D)** — 0 % / 50 % / 100 % obstruction × 3 runs + bolted/unbolted mount comparison
10. **Cycling** — 3× ON/OFF drift capture
11. **Pump-test dialog** — closed-valve pressure/current + open-valve pressure/current
12. **Review** — visual verification of every captured value
13. **Finalise** — writes tpqi.json, summary.json, diagnostics.json

---

## 5. When a sensor drops mid-test

| Symptom | Root cause (most likely) | Action |
|---|---|---|
| One thermocouple → NaN | probe unplugged or MAX6675 CS pin loose | **finish the test** — pipeline handles NaN, downstream marks the probe missing rather than fabricating |
| TAMB → NaN | DHT22 unplugged or 5 V dropped | ambient enters heating math as `null`; finish, note in log |
| All PZEM ages → STALE / never | SSR wire loose, or CT loop broken, or PZEM lost 5 V | STOP motor. Check the 250 000 baud line, PZEM 5 V, CT loop (**8 turns**, ring not opened) |
| V=0 with SSR on | mains not reaching PZEM live | check mains cable + fuse, NOT the PZEM itself |
| App silently doing nothing | reader thread died; look at `~/Desktop/TPQI_Data/logs/central.log` | `Ctrl+C` and relaunch |

**Never abort by killing the app** — use the Abort button on the test screen. It writes a partial record. Killing loses data.

---

## 6. What each rig LED / relay means

- **SSR (motor mains, PIN 4)** — HIGH = motor energised. App shows "M1" ACK'd.
- **Test relay (INA226, PIN 5)** — **DO NOT USE**. Banned by D-77 (capacitor-discharge damage). App will not send R1.
- **Onboard L LED (PIN 13)** — solid = firmware alive; blinking during I²C = something on the bus is holding SDA low.

---

## 7. If it all goes sideways

- **Central log**: `tail -f ~/Desktop/TPQI_Data/logs/central.log`
- **Rejected serial lines**: `~/Desktop/TPQI_Data/raw/rejected.log`
- **Firmware traffic**: shown in the app terminal (`[banner]` prefix)
- **Full rerun on a captured motor** (no rig needed):
  ```bash
  python -m scripts.replay_all_motors
  ```

---

## 8. If you brick the Arduino during upload

- Unplug USB, wait 5 s, plug back in
- Press RESET on the Mega just as `arduino-cli upload` prints `avrdude`
- If port disappears from `/dev/ttyUSB*`: `sudo dmesg | tail` — look for `ch341` messages
- Last resort: reflash bootloader via ISP header (not needed unless you overwrote fuses — you didn't)

---

_END — one page. Adjust and commit; do not delete._
