# Arduino Setup — automated

There is now a script that does the whole install for you.

## One command

From the `firmware/` folder, run:

```bash
bash arduino_setup.sh
```

That command:

1. Installs **arduino-cli** into `~/.local/bin` if it isn't already there.
2. Refreshes the Arduino board + library indexes.
3. Installs the **AVR core** (for the Mega 2560).
4. Installs every library the firmware needs — `MPU6050`, `PZEM-004T-v30`,
   `MAX6675 library`, `DHT sensor library`, `Adafruit Unified Sensor`,
   `INA226_WE`.
5. Checks whether you're in the Linux **dialout** group (needed for serial
   access) and tells you the exact `sudo` line if you aren't.
6. Detects a connected Mega via `arduino-cli board list`.
7. Compiles the firmware (`engi401_rig.ino`) and prints the sketch-size line.
8. Prints the next-step commands.

Idempotent — safe to re-run any time.

## Extra one-liners

```bash
bash arduino_setup.sh --upload     # ...and upload the firmware to the Mega
bash arduino_setup.sh --monitor    # ...and stream the serial output at 250000 baud
bash arduino_setup.sh --scan       # upload the I²C address-scanner sketch instead
```

**Expected I²C scan output for this rig:**
```
Found: 0x40   ← INA226
Found: 0x68   ← MPU6050 (Support-A mount, single MPU per D-17)
```
If a device is missing, its wiring or power is wrong — fix it before running
the real firmware. If you see `0x69` too, something is jumpered to VCC that
shouldn't be (leftover from the two-MPU setup).

## What the script CAN'T do — you still have to

- **Physically plug in the Mega** for `--upload` to work. The script tells
  you if it can't find one.
- **Add yourself to the dialout group** on Linux (`sudo usermod -a -G dialout $USER`
  then log out and back in). One-time.
- **Sanity-check the sensor streams once uploaded.** After `--monitor`:
  - `V,…` lines fire ~100/second.
  - `S,…` lines fire 5/second.
  - Tap the MPU on the motor mount → the last three fields on `V,` spike.
  - Breathe on the DHT22 → `TAMB` in `S,` rises 1–2 °C.
  - Touch a warm object to a K-thermocouple → its `T` field jumps.
  - Spin the shaft past the Hall sensor → RPM briefly non-zero.

## Common failures + fixes

| Symptom | Likely cause | Fix |
|---|---|---|
| `Serial Monitor shows garbage` | Baud is 115200 instead of 250000. | Change baud dropdown to 250000. |
| PZEM reads `nan` | RX/TX crossed, or PZEM AC side not on mains. | Crosses: Arduino `D18 (TX1) → PZEM RX`, `D19 (RX1) → PZEM TX`. |
| RPM stays 0 | Shaft magnet too far / weak, or A3144 wired reversed. | Move magnet within ~5 mm of the Hall; pinout is `VCC / OUT / GND`. |
| One thermocouple reads 0 or `nan` | Broken junction or wrong SPI CS pin. | Swap the CS pin numbers in the firmware; test each MAX6675 in isolation. |
| I²C shows only 0x40 (no MPU) | MPU VCC/GND swapped, or SDA/SCL swapped. | Check the pin order printed on the MPU module. |
| Board resets when the motor starts | USB brownout at motor inrush. | Move USB cable away from mains wiring; use shorter, thicker cable. |
| `arduino-cli` not found after install | `$HOME/.local/bin` isn't on your PATH. | Add `export PATH="$HOME/.local/bin:$PATH"` to `~/.zshrc` or `~/.bashrc`. |
| "Access denied" opening `/dev/ttyACM0` | Not in `dialout` group. | `sudo usermod -a -G dialout $USER`, log out and back in. |

## When you connect it to the app

```bash
# from the project root
bash setup_and_run.sh --port /dev/ttyACM0
```

The app auto-anchors KKTC time on connect, logs an NTP-sync snapshot into
`~/Desktop/TPQI_Data/logs/`, and starts driving the test flow.
