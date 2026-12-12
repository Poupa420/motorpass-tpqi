# Workshop checklist v2 (2 December 2026)

This checklist supersedes `CHECKLIST.md` and `05_FINAL_WORKSHOP_CHECKLIST`. It uses existing equipment only. It needs no RPM sensor, no new instrument, and no before/after rewind of any motor.

**Safety, every time:**
- The motor is UNCOUPLED.
- Never go above the measured mains voltage.
- Never lock the shaft.
- UNPLUG before touching anything. Neither the SSR nor the variac isolates the motor.
- Discharge every capacitor.

| # | Task | Time | Why | Equipment |
|---|---|---|---|---|
| 0 | At home, the night before: `./tpqi.sh` → **1** (smoke test, then the kettle trip test with a 1 A nameplate) | 30 min | First exercise of the cut-off on hardware. So far it is validated in software only. | Rig, laptop, kettle |
| 1 | **Meter phase check:** *Calibration ▾ → Meter phase check*, with one run capacitor alone in the motor socket. Discharge it afterwards. | 10 min | Decides whether the no-load rotational estimates at PF 0.2–0.5 hold | One run capacitor |
| 2 | **Confirm the topology of motors #2 and #3**, if they are still at the shop: is there a run capacitor? A start capacitor? A centrifugal switch? Photograph the terminal box and the capacitor labels. Also read motor #2's capacitor label (50 µF or 40 µF?). | 10 min | The records conflict (audit F-02, F-12) | Eyes, phone |
| 3 | **Variac V–I steps** in every routine motor test: 4 steps from mains downward, each ≥ 20 s (*No-load sweep*); stop at the first current rise | 5 min per motor | Separates saturation from a capacitor fault (motor #1 finding); builds a fleet of V–I curves | Variac |
| 4 | **Second-day cold R** on any of motors #1–#3 still at the shop (cold ≥ 2 h, unplugged) | 5 min each | Replaces the single shared two-wire reading | Multimeter |
| 5 | **Measure the bench and the motors for fabrication:** table, the module footprints, motor foot spacing and shaft heights. Photograph from front, side and top. | 20 min | The station CAD uses parametric assumptions; real dimensions go into the Params sheet | Tape measure, phone |
| 6 | Copy `Desktop/TPQI_Data` to a USB stick | 5 min | Raw data cannot be re-taken | USB stick |

**Back home:**
1. Run `./tpqi.sh` → **3**.
2. Re-run `FINAL_VERIFICATION_AND_DESIGN/tools/independent_verify.py` and `sensor_study.py`.
3. Update the Params sheet in `05_BASE_STATION_CAD/TPQI_Base_Station.FCStd` with the measured dimensions, then run `freecadcmd tools/cad/build_station.py`.
