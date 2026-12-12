"""Hardware smoke test — one command, PASS/FAIL per device, and what to
physically check on every FAIL.

Usage:
    "$PY" scripts/hardware_smoke_test.py --port /dev/ttyUSB0
    "$PY" scripts/hardware_smoke_test.py --port /dev/ttyUSB0 --toggle-ssr
    "$PY" scripts/hardware_smoke_test.py --port /dev/ttyUSB0 --toggle-ssr --expect-load

Wiring assumed (D-116): Wall → PZEM → SSR → Motor. The PZEM is upstream
of the SSR, so it sees mains and answers Modbus even with the SSR OFF:
V ≈ 230 V, HZ ≈ 50 Hz and fresh D-112 ages are expected at idle, and the
current must be ~0 while the SSR is commanded OFF.

`--toggle-ssr` energises the SSR for ENERGISE_S seconds (motor mounted,
shaft free, hands clear). `--expect-load` additionally requires the PZEM
current to rise while energised (a load must be plugged in).

Exit code 0 = no FAIL. Only dependency: pyserial.
"""
from __future__ import annotations

import argparse
import math
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

BAUD = 250_000
DEFAULT_PORT = "/dev/ttyUSB0"
BOOT_WATCH_S = 8.0     # banner incl. 127-address I2C scan completes in ~3–4 s
STREAM_WATCH_S = 3.0   # 15 S lines + ~300 V lines
ENERGISE_S = 2.5       # ≥ 2 PZEM round-robin cycles (5 registers × 200 ms)
MIN_BUILD = 181        # D-147 watchdog/ages, D-148 loop, D-155 DHT removed, D-157/D-161/D-163/D-169 thermocouples, D-174 burst grid, D-176 MPU freeze guard
PROBE_SPREAD_C = 5.0     # UNSOURCED: cold motor, probes on one housing
WATCHDOG_S = (4.0, 7.0) # D-147: firmware trips at 5 s of PC silence (+ loop/serial slack)

# Instrument-liveness limits — NOT power-quality or motor verdicts.
FRESH_AGE_MS = 3000          # SOURCED — D-114 Lock 3 age budget (3.0 s)
MAINS_V = (207.0, 253.0)     # SOURCED — IEC 60038:2009 Table 1: 230 V ± 10 %
MAINS_HZ = (49.0, 51.0)      # SOURCED — EN 50160:2010 §4.2.1: 50 Hz ± 2 % (system without synchronous interconnection)
SSR_OFF_MAX_I_RAW = 0.2      # UNSOURCED — above SSR snubber leakage × 8 CT turns, far below any motor current
LOAD_MIN_RISE_A = 0.2        # UNSOURCED — energised I_raw must exceed the OFF reading by this (--expect-load)
TC_PLAUSIBLE_C = (-10.0, 150.0)   # UNSOURCED — bench range; a floating MAX6675 reads 0.0 or 1023.75 °C
GRAVITY_G = (0.8, 1.2)       # UNSOURCED — |a| at rest ≈ 1 g on the ±2 g range
VIB_MIN_HZ = 50.0            # UNSOURCED — firmware streams ~100 Hz; half that = loop stalling

HINT = {
    "serial": "USB cable seated? `ls /dev/ttyUSB* /dev/ttyACM*`; nothing else (app, IDE "
              "serial monitor) holding the port.",
    "banner": "Sketch not flashed or board not booting: re-flash (see BENCH checklist); "
              "check the Mega's power LED.",
    "build": "Old flash. Re-flash firmware/engi401_rig/engi401_rig.ino; banner must read "
             f"FIRMWARE_BUILD … D{MIN_BUILD}+ and CAPS with AGES=on, DLPF_CONTINUOUS=44Hz, FLOW=off.",
    "i2c": "I2C bus dead or shorted: Mega SDA=20, SCL=21; MPU6050 header order is "
           "VCC-GND-SCL-SDA (SCL BEFORE SDA).",
    "mpu": "MPU6050 not answering at 0x68: 3.3/5 V + GND at the GY-521, SCL/SDA not swapped "
           "(header is VCC-GND-SCL-SDA), AD0 low.",
    "dlpf": "Firmware predates D-100 (DLPF write gated): re-flash.",
    "stream": "No S lines: firmware hung after banner — power-cycle the Mega; if it repeats, "
              "an I2C device is holding the bus (unplug MPU and retry).",
    "ages": "No A lines: firmware predates D-112 — re-flash.",
    "pzem": "PZEM not answering Modbus: (1) PZEM 5V pin on the Mega 5V pin, PZEM GND on Mega "
            "GND — one 5 V source only, no USB-TTL adapter (D-120); (2) PZEM TX → Mega RX1 pin 19, "
            "PZEM RX → Mega TX1 pin 18 (crossed); (3) mains present on the PZEM's AC voltage terminals; (4) firmware "
            "accepts reply address 0xF8 or 0x01 (D-119) — a unit set to any other slave address "
            "fails every read: report it, do not edit firmware on the bench.",
    "pzem_partial": "Some PZEM registers refresh, others not: intermittent CRC errors — reseat "
                    "the TTL wires, keep them away from mains cabling, check the Mega 5 V pin feeds the PZEM; `D1` on the serial console dumps failed frames (D-147).",
    "mains": "PZEM answers but V/HZ implausible: AC voltage terminals not on the wall side. "
             "Wiring must be Wall → PZEM → SSR → Motor. HZ = 0 means no AC at the PZEM.",
    "ssr_off": "DANGER — current flows with the SSR commanded OFF: SSR failed short (the usual "
               "SSR failure) or bypassed. Unplug mains before touching anything; replace the SSR.",
    "tc": "Thermocouple open or MAX6675 not reading: probe plugged into its MAX6675, CS pins "
          "7/8/9 one per board, SCK/SO shared, polarity (yellow +, red −).",
    "dht": "DHT22 missing: data on pin 6, 10 kΩ pull-up, 5 V + GND.",
    "vib": "Vibration stream missing/slow or |a| ≠ 1 g: MPU wiring (see MPU hint); a stuck "
           "MPU reads all zeros.",
    "ack": "Command not acknowledged: firmware not reading Serial input — re-flash; check "
           "nothing else is writing to the port.",
    "load": "No current with SSR ON: SSR input (Mega pin 22 → SSR +, GND → SSR −), SSR output "
            "in series with the motor LIVE, CT around the LIVE wire only (not neutral, not "
            "both), load plugged into the SSR-switched socket.",
}


@dataclass
class Result:
    device: str
    passed: Optional[bool]
    detail: str = ""
    hint: str = ""

    def line(self) -> str:
        badge = "PASS" if self.passed else ("FAIL" if self.passed is False else "SKIP")
        out = f"  [{badge}] {self.device:<28s}  {self.detail}"
        if self.passed is False and self.hint:
            out += f"\n         CHECK: {self.hint}"
        return out


@dataclass
class SmokeReport:
    results: list = field(default_factory=list)

    def add(self, device: str, passed: Optional[bool], detail: str = "", hint: str = ""):
        self.results.append(Result(device, passed, detail, hint))

    def failed(self) -> list:
        return [r for r in self.results if r.passed is False]

    def print(self) -> int:
        print("\nHardware smoke-test summary")
        print("=" * 72)
        for r in self.results:
            print(r.line())
        print("=" * 72)
        fails = self.failed()
        print(f"{sum(1 for r in self.results if r.passed)} pass · {len(fails)} fail · "
              f"{sum(1 for r in self.results if r.passed is None)} skip")
        print("RESULT: " + ("PASS" if not fails else "FAIL — " + ", ".join(r.device for r in fails)))
        return 0 if not fails else 1


def _read_lines(ser, seconds: float) -> list[str]:
    """Read every line arriving within `seconds` seconds. Non-blocking."""
    return [ln for _, ln in _read_stamped(ser, seconds)]


def _read_mono(ser, seconds: float) -> list[tuple[float, str]]:
    """Lines paired with time.monotonic() at arrival (the app's clock, D-156)."""
    m0 = time.monotonic()
    return [(m0 + t, ln) for t, ln in _read_stamped(ser, seconds)]


def _read_stamped(ser, seconds: float) -> list[tuple[float, str]]:
    """Like _read_lines, each line paired with its arrival time (s since call)."""
    out: list[tuple[float, str]] = []
    t0 = time.time()
    end = t0 + seconds
    buf = b""
    while time.time() < end:
        n = ser.in_waiting
        if n:
            buf += ser.read(n)
            while b"\n" in buf:
                line, _, buf = buf.partition(b"\n")
                out.append((time.time() - t0, line.decode("utf-8", errors="replace").strip()))
        else:
            time.sleep(0.02)
    return out


def _last(lines: list[str], tag: str, lengths: tuple[int, ...]) -> Optional[list[str]]:
    """Last well-formed `tag,...` line; partial lines from a race are skipped."""
    for line in reversed(lines):
        if line.startswith(tag + ","):
            parts = line.split(",")
            if len(parts) in lengths:
                return parts
    return None


def _f(parts: Optional[list[str]], i: int) -> float:
    try:
        return float(parts[i]) if parts else math.nan
    except (ValueError, IndexError):
        return math.nan


# S line slots (incl. tag): 1=V 2=I_pzem(raw) 3=P 4=PF 5=HZ 6=RPM 7..9=T 10=TAMB
_S_LEN = (14, 16)   # legacy 13-field / D-95 15-field
_A_LEN = (6,)       # D-112: tag + V/I/P/PF/HZ ages


def evaluate(boot: list[str], stream: list[str], on: Optional[list[str]] = None,
             off: Optional[list[str]] = None, expect_load: bool = False) -> SmokeReport:
    """Pure: firmware output lines → report. `on`/`off` are the lines read
    after M1 / M0 when --toggle-ssr was used."""
    rep = SmokeReport()
    if not boot:
        rep.add("Firmware boot banner", False, "no lines received", HINT["banner"])
        return rep
    rep.add("Firmware boot banner", True, f"{len(boot)} lines")

    build = next((ln for ln in boot if "FIRMWARE_BUILD" in ln), "")
    caps = next((ln for ln in boot if "FIRMWARE_CAPS" in ln), "")
    m = re.search(r"\bD(\d{2,4})\b", build)
    missing = [c for c in ("AGES=on", "DLPF_CONTINUOUS=44Hz", "FLOW=off") if c not in caps]
    ok = bool(m) and int(m.group(1)) >= MIN_BUILD and not missing
    rep.add("Firmware build stamp", ok,
            f"{build.strip() or 'no FIRMWARE_BUILD'} | {caps.strip() or 'no FIRMWARE_CAPS'}"
            + (f" | missing {missing}" if missing else ""), HINT["build"])

    addrs = {a.lower() for ln in boot for a in re.findall(r"Found device at (0x[0-9a-fA-F]{2})", ln)}
    rep.add("I2C bus scan", bool(addrs), f"devices at {sorted(addrs)}" if addrs else "none found",
            HINT["i2c"])
    if any("MPU6050 OK" in ln for ln in boot):
        rep.add("MPU6050 @ 0x68", True, "WHO_AM_I matched")
    elif "0x68" in addrs:
        rep.add("MPU6050 @ 0x68", True, "on bus (WHO_AM_I clone mismatch is tolerated, D-100)")
    else:
        rep.add("MPU6050 @ 0x68", False, "not on I2C bus", HINT["mpu"])
    rep.add("MPU DLPF write", any("DLPF set" in ln for ln in boot),
            "set unconditionally (D-100)", HINT["dlpf"])
    if any("INA226 OK" in ln for ln in boot):
        rep.add("INA226 @ 0x44", True, "init() succeeded")
    else:
        rep.add("INA226 @ 0x44", None, "not on bus (expected: relay path removed, D-77/D-78)")

    s = _last(stream, "S", _S_LEN)
    a = _last(stream, "A", _A_LEN)
    if s is None:
        rep.add("Slow stream (S, 5 Hz)", False, "no S line", HINT["stream"])
        return rep
    rep.add("Slow stream (S, 5 Hz)", True, f"{sum(ln.startswith('S,') for ln in stream)} S lines")

    if a is None:
        rep.add("D-112 age line (A)", False, "no A line", HINT["ages"])
    else:
        ages = dict(zip(("V", "I", "P", "PF", "HZ"), (int(_f(a, i)) for i in range(1, 6))))
        fresh = {k: 0 <= v <= FRESH_AGE_MS for k, v in ages.items()}
        detail = " ".join(f"{k}={v}" for k, v in ages.items()) + " ms (−1 = never read)"
        if all(fresh.values()):
            rep.add("PZEM Modbus (D-112 ages)", True, detail)
        else:
            rep.add("PZEM Modbus (D-112 ages)", False, detail,
                    HINT["pzem"] if not any(fresh.values()) else HINT["pzem_partial"])

    v, i_off, hz = _f(s, 1), _f(s, 2), _f(s, 5)
    rep.add("Mains seen by PZEM", MAINS_V[0] <= v <= MAINS_V[1] and MAINS_HZ[0] <= hz <= MAINS_HZ[1],
            f"V={v} V (want {MAINS_V[0]:.0f}–{MAINS_V[1]:.0f}) HZ={hz} (want "
            f"{MAINS_HZ[0]:.0f}–{MAINS_HZ[1]:.0f})", HINT["mains"])
    rep.add("Current with SSR OFF", i_off <= SSR_OFF_MAX_I_RAW,
            f"I_raw={i_off} A (want ≤ {SSR_OFF_MAX_I_RAW})", HINT["ssr_off"])

    for slot, name in ((7, "MAX6675 T_fan (CS7)"), (8, "MAX6675 T_shaft (CS8)"),
                       (9, "MAX6675 T_cable (CS9)")):
        t = _f(s, slot)
        rep.add(name, TC_PLAUSIBLE_C[0] <= t <= TC_PLAUSIBLE_C[1], f"{t} °C", HINT["tc"])
    # D-157: a faulty channel can return a PLAUSIBLE value (CS8 read 113 °C at
    # room temperature on 2026-10-24). With the SSR off and no motor heat,
    # the three housing probes must agree.
    tcs = [_f(s, k) for k in (7, 8, 9)]
    ok_t = [t for t in tcs if TC_PLAUSIBLE_C[0] <= t <= TC_PLAUSIBLE_C[1]]
    if len(ok_t) >= 2:
        spread = max(ok_t) - min(ok_t)
        rep.add("Probes agree at rest", spread <= PROBE_SPREAD_C,
                f"spread {spread:.2f} °C over {len(ok_t)} probes (want ≤ {PROBE_SPREAD_C})",
                "one MAX6675 channel reads a wrong but plausible value: swap its probe with a good "
                "one at the screw terminals — fault follows the probe → probe, stays → board (D2 dumps raw words)")
    tamb = _f(s, 10)
    # D-155: the DHT22 is removed; ambient comes from the MAX6675s at day start.
    rep.add("DHT22 TAMB", None if math.isnan(tamb) else True,
            "removed (D-155); NaN as expected" if math.isnan(tamb) else f"{tamb} °C")

    vib = [p for p in (ln.split(",") for ln in stream if ln.startswith("V,")) if len(p) == 7]
    rate = len(vib) / STREAM_WATCH_S
    g = [math.sqrt(sum(_f(p, k) ** 2 for k in (4, 5, 6))) for p in vib]
    g_mean = sum(g) / len(g) if g else math.nan
    rep.add("Vibration stream (MPU)", rate >= VIB_MIN_HZ and GRAVITY_G[0] <= g_mean <= GRAVITY_G[1],
            f"{rate:.0f} Hz, |a| mean {g_mean:.3f} g (want ≥ {VIB_MIN_HZ:.0f} Hz, "
            f"{GRAVITY_G[0]}–{GRAVITY_G[1]} g)", HINT["vib"])

    if on is not None:
        rep.add("SSR command M1", any("# ACK M1" in ln for ln in on), "ACK" , HINT["ack"])
        rep.add("SSR command M0", any("# ACK M0" in ln for ln in (off or [])), "ACK", HINT["ack"])
        s_on, a_on = _last(on, "S", _S_LEN), _last(on, "A", _A_LEN)
        i_on, i_age = _f(s_on, 2), _f(a_on, 2)
        detail = f"I_raw ON={i_on} A vs OFF={i_off} A, I age {i_age:.0f} ms"
        if expect_load:
            rep.add("Load current with SSR ON",
                    i_on - i_off >= LOAD_MIN_RISE_A and 0 <= i_age <= FRESH_AGE_MS,
                    detail + f" (want rise ≥ {LOAD_MIN_RISE_A} A)", HINT["load"])
        else:
            rep.add("Load current with SSR ON", None, detail + " — not judged (no --expect-load)")
    return rep


def watchdog_result(lines: list[tuple[float, str]]) -> Result:
    """D-147: after M1 and then PC silence, the firmware must open the SSR by
    itself (`# WATCHDOG M0 host silent`) between WATCHDOG_S seconds."""
    t = next((ts for ts, ln in lines if "# WATCHDOG M0" in ln), None)
    ok = t is not None and WATCHDOG_S[0] <= t <= WATCHDOG_S[1]
    return Result("SSR host-silence watchdog", ok,
                  "no WATCHDOG line" if t is None else f"tripped after {t:.1f} s",
                  "" if ok else f"expected a trip {WATCHDOG_S[0]}–{WATCHDOG_S[1]} s after M1; reflash D163+")


def merge_usb_pzem(stamped: list[tuple[float, str]], frame_at) -> list[str]:
    """D-156: the app's merge, applied to the smoke-test capture. Each S line
    takes the USB PZEM frame newest at its arrival (PC monotonic) and gets a
    matching A line with that frame's age; the Mega's own A lines are dropped."""
    out: list[str] = []
    for t, ln in stamped:
        if ln.startswith("A,"):
            continue
        if ln.startswith("S,"):
            p = ln.split(",")
            f = frame_at(t)
            if len(p) >= 6:
                if f is None:
                    p[1:6] = ["nan"] * 5; age = -1
                else:
                    p[1:6] = [str(f.V), str(f.I), str(f.P), str(f.PF), str(f.HZ)]
                    age = max(0, round(1000 * (t - f.t_mono)))
                out += [",".join(p), "A," + ",".join([str(age)] * 5)]
                continue
        out.append(ln)
    return out


def usb_pzem_result(ok: int, fail: int) -> Result:
    pct = 100.0 * fail / max(1, ok + fail)
    return Result("PZEM USB frames (D-156)", ok > 0 and pct < 2.0, f"ok={ok} fail={fail} ({pct:.1f} %)",
                  "" if ok > 0 and pct < 2.0 else "PZEM USB cable: check the port name and the 5V/GND/TX/RX end")


def run_smoke_test(port: str, toggle_ssr: bool = False, expect_load: bool = False,
                   check_watchdog: bool = False, pzem_port: Optional[str] = None) -> SmokeReport:
    import serial
    try:
        # CH340 clones reset on DTR; dsrdtr/rtscts off (CLAUDE.md gotcha).
        ser = serial.Serial(port, BAUD, timeout=0.05, dsrdtr=False, rtscts=False)
    except serial.SerialException as e:
        rep = SmokeReport(); rep.add("Serial port open", False, f"{port}: {e}", HINT["serial"])
        return rep
    pz = None
    if pzem_port:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from app.pzem_usb import PzemUsbReader
        pz = PzemUsbReader(pzem_port); pz.start()

    def grab(seconds: float) -> list[str]:
        st = _read_mono(ser, seconds)
        return merge_usb_pzem(st, pz.frame_at) if pz else [ln for _, ln in st]
    print(f"Watching banner for {BOOT_WATCH_S:.1f} s …")
    boot = _read_lines(ser, BOOT_WATCH_S)
    print(f"Watching streams for {STREAM_WATCH_S:.1f} s …")
    stream = grab(STREAM_WATCH_S)
    on = off = None
    if toggle_ssr:
        print(f"SSR ON for {ENERGISE_S} s (M1) …")
        ser.reset_input_buffer(); ser.write(b"M1\n")
        on = grab(ENERGISE_S)
        ser.write(b"M0\n")
        off = grab(1.0)
    wd = None
    if check_watchdog:
        print("SSR ON (M1), then PC silent for 8 s — the firmware must cut it …")
        ser.reset_input_buffer(); ser.write(b"M1\n")
        wd = [(t, ln) for t, ln in _read_stamped(ser, 8.0) if ln.startswith("#")]
        ser.write(b"M0\n")                     # belt and braces
        _read_lines(ser, 0.5)
    ser.close()
    rep = evaluate(boot, stream, on, off, expect_load)
    if pz is not None:
        pz.stop()
        rep.results.append(usb_pzem_result(pz.ok, pz.fail))
    if wd is not None:
        rep.results.append(watchdog_result(wd))
    rep.results.insert(0, Result("Serial port open", True, f"{port} @ {BAUD} baud"))
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default=DEFAULT_PORT, help=f"serial port (default {DEFAULT_PORT})")
    ap.add_argument("--toggle-ssr", action="store_true",
                    help=f"energise the SSR for {ENERGISE_S} s and check M1/M0 ACKs")
    ap.add_argument("--expect-load", action="store_true",
                    help="with --toggle-ssr: FAIL unless the PZEM current rises (load plugged in)")
    ap.add_argument("--check-watchdog", action="store_true",
                    help="energise, go silent 8 s, and check the firmware cuts the SSR (D-147)")
    ap.add_argument("--pzem-port", default=None,
                    help="D-156: the PZEM's own USB cable (e.g. /dev/ttyUSB1); PZEM checks use it")
    args = ap.parse_args()
    return run_smoke_test(args.port, args.toggle_ssr, args.expect_load, args.check_watchdog,
                          args.pzem_port).print()


if __name__ == "__main__":
    sys.exit(main())
