"""Per-line serial validation (COWORK §12).

Each incoming line is either:
  * `S,<V,I,P,PF,HZ,_,T_fan,T_shaft,T_cable,TAMB[,_,_,_[,_,_]]>` — slow @ 5 Hz
  * `V,<ax1,ay1,az1,ax2,ay2,az2>` — vibration @ 100 Hz
  * anything else → reject.

Historical firmware ships 13- or 15-field slow streams; the FLOW /
FLOWPULSES / RPM / SOUND / V_INA / I_INA columns are DISCARDED at parse
time. Rationale:
  - RPM: Hall channel never worked; handheld tach owns RPM (D-24).
  - SOUND: MAX9814 unusable (D-20).
  - V_INA/I_INA: INA226 banned (D-77).
  - FLOW/FLOWPULSES: pump flow meter removed from the project (D-95);
    pump-condition data is now entered via the Pump Test dialog into
    pump_condition.json (D-80). Firmware reflash to drop the bytes
    entirely is deferred to the next firmware rev; historical raw
    CSVs still load unchanged because we read by index.

Every kept field is bounds-checked against RANGE in config.py. Bad
lines return None (never crash the pipeline).

AUDIT-FIX #1 (D-41): T_fan/T_shaft/T_cable/TAMB accept NaN as
"probe disconnected / read failed"; the SlowSample is still returned
with those set to `float("nan")` so other fields on the same tick are
not lost. Downstream code (median, slope, heating-report) filters NaN.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from .config import (
    RANGE,
    TAG_AGE,
    TAG_BURST,
    TAG_SLOW,
    TAG_VIB,
)


@dataclass
class SlowSample:
    V: float
    I_pzem: float
    P: float
    PF: float
    HZ: float
    T_fan: float
    T_shaft: float
    T_cable: float
    TAMB: float
    # raw text for the black-box log:
    raw_line: str = ""
    # D-157: temperature channels nulled because the probe value was outside
    # RANGE["T"] (e.g. an open MAX6675 reading 2046 °C) — "name=value" each.
    t_faults: tuple = ()
    # D-95: FLOW / FLOWPULSES removed from the SlowSample data model.
    # Historical CSV readers that positionally accessed these columns
    # are unaffected because they load by index; callers that read
    # SlowSample.FLOW should be updated (see the flow-removal deviation).

    def as_dict(self) -> dict:
        return {
            "V": self.V, "I_pzem": self.I_pzem, "P": self.P, "PF": self.PF,
            "HZ": self.HZ,
            "T_fan": self.T_fan, "T_shaft": self.T_shaft,
            "T_cable": self.T_cable, "TAMB": self.TAMB,
        }


@dataclass
class VibSample:
    ax1: float; ay1: float; az1: float          # 0x68 = rig-leg baseline
    ax2: float; ay2: float; az2: float          # 0x69 = Support-A motor mount
    raw_line: str = ""


@dataclass
class BurstSample:
    """D-73 Option A — 250 Hz burst sample (tag 'B').

    Format: B,<t_ms>,<ax>,<ay>,<az>
      t_ms  — ms since burst_start (monotonic, Arduino millis offset)
      ax/ay/az — g units, same ±2g/16384 scale as VibSample
    """
    t_ms: int
    ax: float
    ay: float
    az: float
    raw_line: str = ""


@dataclass
class AgeSample:
    """D-112 per-field PZEM ages (tag 'A'). Emitted parallel to every S line.

    Each field is the age (ms) of the corresponding value on the last S line,
    computed as (now - last_ok_ms) inside the firmware. Sentinel `-1` means
    the register has never been read successfully since boot (motor off,
    Modbus failure, wiring). Downstream cross-field products (P = V·I·PF)
    can now carry genuine per-field synchronisation instead of the D-111
    fleet-median row-age assumption.
    """
    v_age_ms:  int
    i_age_ms:  int
    p_age_ms:  int
    pf_age_ms: int
    hz_age_ms: int
    raw_line:  str = ""

    def as_dict(self) -> dict:
        return {"V_age_ms": self.v_age_ms, "I_age_ms": self.i_age_ms,
                "P_age_ms": self.p_age_ms, "PF_age_ms": self.pf_age_ms,
                "HZ_age_ms": self.hz_age_ms}

    def all_fresh(self, threshold_ms: int) -> bool:
        """True iff every field is fresh (age ≥0 and ≤threshold_ms).
        Age -1 (never-read) counts as NOT fresh."""
        vals = (self.v_age_ms, self.i_age_ms, self.p_age_ms,
                self.pf_age_ms, self.hz_age_ms)
        return all(0 <= a <= threshold_ms for a in vals)


def _in(x: float, lo_hi: tuple[float, float]) -> bool:
    return lo_hi[0] <= x <= lo_hi[1]


def _in_or_nan(x: float, lo_hi: tuple[float, float]) -> bool:
    """Range check that ALSO accepts NaN — used for T/TAMB fields per D-41.
    NaN = 'probe disconnected'; still a valid outcome, not a bad line."""
    if math.isnan(x):
        return True
    return lo_hi[0] <= x <= lo_hi[1]


def parse_line(line: str) -> Optional[SlowSample | VibSample | BurstSample | AgeSample]:
    """Return typed sample or None (bad line, silently rejected)."""
    line = line.strip()
    if not line or "," not in line:
        return None
    tag, _, rest = line.partition(",")
    tag = tag.strip()
    # D-122: keep empty fields. Dropping them re-aligned a corrupted line —
    # 15 fields with two blanks became a "legal" 13 with every later field
    # in the wrong slot. An empty field now fails float() → line rejected.
    # (No firmware line ends with a trailing comma.)
    parts = [p.strip() for p in rest.split(",")]

    try:
        if tag == TAG_SLOW:
            # Firmware wire format (historical): 13 or 15 CSV fields.
            #   S, V, I, P, PF, HZ, RPM, T_fan, T_shaft, T_cable, TAMB, SOUND,
            #      FLOW, FLOWPULSES [, V_INA, I_INA]
            # RPM (5), SOUND (10), FLOW (11), FLOWPULSES (12),
            # V_INA/I_INA (13-14) are all DROPPED at parse time
            # (D-78 removed RPM/SOUND/INA226; D-95 removes flow).
            if len(parts) not in (13, 15):
                return None
            floats_12 = [float(p) for p in parts[:12]]
            V, I_pzem, P, PF, HZ = floats_12[0:5]
            T_fan, T_shaft, T_cable, TAMB = floats_12[6:10]

            checks = [
                _in(V, RANGE["V"]),
                _in(I_pzem, RANGE["I_pzem"]),
                _in(P, RANGE["P"]),
                _in(PF, RANGE["PF"]),
                _in(HZ, RANGE["HZ"]),
            ]
            if not all(checks):
                return None
            # D-157: one impossible probe value used to reject the WHOLE line
            # (V/I/P/PF and the good probes lost). Now only that channel is
            # NaN (= probe fault, D-41) and the fault is reported.
            temps = {"T_fan": T_fan, "T_shaft": T_shaft, "T_cable": T_cable, "TAMB": TAMB}
            faults = tuple(f"{k}={v}" for k, v in temps.items() if not _in_or_nan(v, RANGE["T"]))
            T_fan, T_shaft, T_cable, TAMB = (v if _in_or_nan(v, RANGE["T"]) else float("nan")
                                             for v in temps.values())
            return SlowSample(V, I_pzem, P, PF, HZ,
                              T_fan, T_shaft, T_cable, TAMB, raw_line=line, t_faults=faults)

        if tag == TAG_VIB:
            if len(parts) != 6:
                return None
            axes = [float(p) for p in parts]
            if not all(_in_or_nan(a, RANGE["AX"]) for a in axes):   # D-176: nan = MPU failed
                return None
            # D-113 fix: explicit kwarg construction. The previous
            # `VibSample(*axes, raw_line=line)` collided at runtime
            # with `raw_line` if `axes` ever had len != 6
            # (`got multiple values for argument 'raw_line'`). The
            # len==6 guard above prevents it today, but the pattern
            # is a bug bomb — explicit binding removes the risk.
            return VibSample(ax1=axes[0], ay1=axes[1], az1=axes[2],
                              ax2=axes[3], ay2=axes[4], az2=axes[5],
                              raw_line=line)

        if tag == TAG_AGE:
            # D-112: A,V_age,I_age,P_age,PF_age,HZ_age  (int ms; -1 = never-read)
            if len(parts) != 5:
                return None
            ages = [int(float(p)) for p in parts]
            v_age, i_age, p_age, pf_age, hz_age = ages
            # Sanity: age must be -1 (sentinel) OR non-negative and under
            # 10 minutes (600 000 ms) — anything larger indicates a
            # firmware clock wrap or corrupt line.
            for a in ages:
                if a != -1 and not (0 <= a <= 600_000):
                    return None
            return AgeSample(v_age, i_age, p_age, pf_age, hz_age, raw_line=line)

        if tag == TAG_BURST:
            # B,<t_ms>,<ax>,<ay>,<az>
            if len(parts) != 4:
                return None
            t_ms = int(float(parts[0]))
            if not (0 <= t_ms <= 2**31):  # Arduino millis() fits in signed 32-bit
                return None
            ax, ay, az = float(parts[1]), float(parts[2]), float(parts[3])
            if not all(_in_or_nan(a, RANGE["AX"]) for a in (ax, ay, az)):   # D-176
                return None
            return BurstSample(t_ms, ax, ay, az, raw_line=line)

    except (ValueError, TypeError):
        return None
    return None
