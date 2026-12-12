"""Motor-folder + JSON/CSV writer (COWORK §12).

Enforces the folder tree:
    <base>/data/DDMMYYYY#N/
        nameplate.json
        tpqi.json
        raw_resistance.json
        raw_coldstart.csv
        raw_noload.csv
        raw_operational.csv
        raw_pump.csv        (only if pump=YES)
        expert_grade.json
        summary.json
        session_log.txt

Refuses to overwrite required test data once written (immutability rule).
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from .config import KKTC_TZ, OPTIONAL_TESTS

# ─────────────────────────────────────────────────────────────────────────────
# Motor ID  DDMMYYYY#N
# ─────────────────────────────────────────────────────────────────────────────
_ID_RX = re.compile(r"^(\d{2})(\d{2})(\d{4})#(\d{1,3})$")


@dataclass
class MotorId:
    raw: str
    day: int
    month: int
    year: int
    n: int

    @classmethod
    def parse(cls, s: str) -> "MotorId":
        s = s.strip().upper()
        m = _ID_RX.match(s)
        if not m:
            raise ValueError(f"motor id '{s}' does not match DDMMYYYY#N")
        return cls(raw=s, day=int(m[1]), month=int(m[2]),
                   year=int(m[3]), n=int(m[4]))



# ─────────────────────────────────────────────────────────────────────────────
# Nameplate dataclass
# ─────────────────────────────────────────────────────────────────────────────
def nameplate_num(v) -> Optional[float]:
    """D-168: a nameplate number, or None when blank / N/A / legacy 0.0."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f != 0.0 and f == f else None


@dataclass
class Nameplate:
    # D-168 (P4): every numeric field is None when unknown / N/A (R3) — no
    # nameplate quantity can legitimately be 0, so a legacy 0.0 reads as None.
    manufacturer: str
    p_rated_kw: Optional[float]
    v_rated_v: Optional[float]
    i_rated_a: Optional[float]
    speed_rpm: Optional[float]
    f_rated_hz: Optional[float]
    insulation_class: str
    pf_nameplate: Optional[float]
    duty: str
    ip_rating: str
    run_cap_uf: Optional[float]          # NAMEPLATE value (stamped on the cap)
    run_cap_uf_measured: Optional[float] # MEASURED value from workshop LCR/multimeter
    wire_gauge_mm: Optional[float]
    r_nominal_ohm: Optional[float]       # auto-computed from wire gauge (may be overridden)
    has_pump: bool
    # Bearing condition disclosed by the workshop at intake — covariate for
    # vibration + cycling-drift analysis downstream.  See motor_id.BEARING_OPTIONS.
    bearings_condition: str = "unknown"
    na_flags: dict = field(default_factory=dict)   # {"speed_rpm": True} = NA

    def as_dict(self) -> dict:
        cap_delta_pct = None
        if self.run_cap_uf and self.run_cap_uf_measured:
            cap_delta_pct = round(
                100.0 * (self.run_cap_uf_measured - self.run_cap_uf) / self.run_cap_uf, 1)
        return {
            "manufacturer": self.manufacturer,
            "p_rated_kw": self.p_rated_kw,
            "v_rated_v": self.v_rated_v,
            "i_rated_a": self.i_rated_a,
            "speed_rpm": self.speed_rpm,
            "f_rated_hz": self.f_rated_hz,
            "insulation_class": self.insulation_class,
            "pf_nameplate": self.pf_nameplate,
            "duty": self.duty,
            "ip_rating": self.ip_rating,
            "run_cap_uf_nameplate": self.run_cap_uf,
            "run_cap_uf_measured":  self.run_cap_uf_measured,
            "run_cap_delta_pct":    cap_delta_pct,
            "wire_gauge_mm": self.wire_gauge_mm,
            # Range endpoints + raw text (may be None if legacy) so a reviewer
            # can see whether wire_gauge_mm is a single caliper reading or the
            # mean of a range across two winding diameters (main + aux).
            "wire_gauge_mm_min": getattr(self, "wire_gauge_mm_min", None),
            "wire_gauge_mm_max": getattr(self, "wire_gauge_mm_max", None),
            "wire_gauge_mm_raw": getattr(self, "wire_gauge_mm_raw", None),
            "r_nominal_ohm": self.r_nominal_ohm,
            "has_pump": self.has_pump,
            "bearings_condition": self.bearings_condition,
            "na_flags": self.na_flags,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Nameplate":
        """Reconstruct a Nameplate from a saved nameplate.json.
        Handles both the current key names and any legacy variants."""
        np = cls(
            manufacturer     = d.get("manufacturer", "") or "",
            p_rated_kw       = nameplate_num(d.get("p_rated_kw")),
            v_rated_v        = nameplate_num(d.get("v_rated_v")),
            i_rated_a        = nameplate_num(d.get("i_rated_a")),
            speed_rpm        = nameplate_num(d.get("speed_rpm")),
            f_rated_hz       = nameplate_num(d.get("f_rated_hz")),     # D-168: was a 50 Hz stand-in
            insulation_class = d.get("insulation_class", "") or "",
            pf_nameplate     = nameplate_num(d.get("pf_nameplate")),
            duty             = d.get("duty", "") or "",
            ip_rating        = d.get("ip_rating", "") or "",
            run_cap_uf       = nameplate_num(d.get("run_cap_uf_nameplate", d.get("run_cap_uf"))),
            run_cap_uf_measured = nameplate_num(d.get("run_cap_uf_measured")),
            wire_gauge_mm    = nameplate_num(d.get("wire_gauge_mm")),
            r_nominal_ohm    = nameplate_num(d.get("r_nominal_ohm")),
            has_pump         = bool(d.get("has_pump", False)),
            bearings_condition = d.get("bearings_condition", "unknown") or "unknown",
            na_flags         = dict(d.get("na_flags") or {}),
        )
        # Restore wire-gauge range extras if the JSON has them (post-D-29).
        _wmin = d.get("wire_gauge_mm_min")
        _wmax = d.get("wire_gauge_mm_max")
        _wraw = d.get("wire_gauge_mm_raw")
        if _wmin is not None: setattr(np, "wire_gauge_mm_min", float(_wmin))
        if _wmax is not None: setattr(np, "wire_gauge_mm_max", float(_wmax))
        if _wraw is not None: setattr(np, "wire_gauge_mm_raw", str(_wraw))
        return np


# ─────────────────────────────────────────────────────────────────────────────
# MotorFolder — the per-motor filesystem handle
# ─────────────────────────────────────────────────────────────────────────────
class MotorFolder:
    def __init__(self, base_dir: Path, mid: MotorId):
        self.base = Path(base_dir) / "data" / mid.raw
        self.mid = mid
        self.base.mkdir(parents=True, exist_ok=True)
        self._log_fh = (self.base / "session_log.txt").open(
            "a", encoding="utf-8")

    # ---- filesystem helpers
    def path(self, name: str) -> Path:
        return self.base / name

    def has(self, name: str) -> bool:
        return (self.base / name).exists()

    # ---- immutability rule
    def _refuse_overwrite(self, path: Path) -> None:
        """Required-test files must never be silently overwritten."""
        required_files = {
            "resistance":    "raw_resistance.json",
            "coldstart_pf":  "raw_coldstart.csv",
            "noload":        "raw_noload.csv",
            "operational":   "raw_operational.csv",
        }
        if path.name in required_files.values() and path.exists():
            raise FileExistsError(
                f"{path.name} already exists for {self.mid.raw}. "
                "Required data cannot be silently overwritten."
            )

    # ---- writes
    def write_json(self, name: str, data: dict, allow_overwrite: bool = False) -> None:
        # D-53 (G-10): atomic write via tempfile + os.replace.  POSIX
        # guarantees os.replace atomic on the same filesystem — a power
        # loss mid-write leaves either the OLD file intact or the NEW file
        # intact, never a half-written truncated JSON.  Critical for KKTC
        # workshop grid environment.
        p = self.base / name
        if not allow_overwrite:
            self._refuse_overwrite(p)
        import os
        import tempfile
        payload = json.dumps(data, indent=2, ensure_ascii=False)
        tmp_fd, tmp_path = tempfile.mkstemp(
            prefix=f".{name}.", suffix=".tmp", dir=str(self.base))
        try:
            with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
                fh.write(payload); fh.flush(); os.fsync(fh.fileno())
            os.replace(tmp_path, p)
        except Exception:
            try: os.unlink(tmp_path)
            except OSError: pass
            raise

    def append_csv(self, name: str, header: list[str], rows: list[list[Any]]) -> None:
        # D-128: never append under a different column header (a resumed
        # pre-D-78 folder has RPM/T1..T3 columns). Mismatched rows go to the
        # first numbered sibling whose header matches: raw_noload.2.csv, …
        p, n = self.base / name, 1
        while p.exists() and _csv_header(p) not in ([], header):
            n += 1
            p = self.base / f"{Path(name).stem}.{n}{Path(name).suffix}"
        if n > 1 and not p.exists():
            self.log(f"{name} has a different column layout — new rows written to {p.name} (D-128)")
        new = not p.exists() or p.stat().st_size == 0
        with p.open("a", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            if new:
                w.writerow(header)
            w.writerows(rows)

    def log(self, msg: str) -> None:
        ts = datetime.now(KKTC_TZ).isoformat(timespec="seconds")
        self._log_fh.write(f"[{ts}] {msg}\n")
        self._log_fh.flush()

    # ---- completion tag
    def completion_status(self, has_pump: bool) -> str:
        # D-188: completion is owned by app.protocol (the mandatory step list).
        # The old REQUIRED_TESTS check could never pass: _test_done had no
        # "cycling" key, so every motor read "incomplete" / "MOTOR ABORTED".
        from .protocol import is_complete
        if not is_complete(self, has_pump):
            return "incomplete"
        done_optional = any(self._test_done(t) for t in OPTIONAL_TESTS)
        if has_pump and self._test_done("pump"):
            done_optional = True
        return "core+optional-complete" if done_optional else "core-complete"

    def _test_done(self, name: str) -> bool:
        return {
            "resistance": self.has("raw_resistance.json"),
            "coldstart_pf": self.has("raw_coldstart.csv"),
            "noload": self.has("raw_noload.csv"),
            "operational": self.has("raw_operational.csv"),
            "installation": self.has("installation_test.json"),
            "cycling": self.has("cycling_test.json"),          # D-188 (was missing)
            "pump": self.has("raw_pump.csv"),
            "pi": self.has("pi_test.json"),
            "sub_b_efficiency": self.has("sub_b_efficiency.json"),
            "expert_grade": self.has("expert_grade.json"),
        }.get(name, False)

    def close(self) -> None:
        try:
            self._log_fh.flush(); self._log_fh.close()
        except Exception:
            pass


def _csv_header(p: Path) -> list[str]:
    with p.open(encoding="utf-8", newline="") as fh:
        return next(csv.reader(fh), [])


def is_new_motor(base_dir: Path, mid: MotorId) -> bool:
    return not (Path(base_dir) / "data" / mid.raw).exists()


def find_all_motor_ids(base_dir: Path) -> list[str]:
    root = Path(base_dir) / "data"
    if not root.exists():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir() and _ID_RX.match(p.name))
