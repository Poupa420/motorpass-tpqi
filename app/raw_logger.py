"""Continuous raw-log 'black box' (COWORK §12).

Writes every VALID serial line to:
    /raw/YYYYMMDD.csv           — slow (5 Hz) stream
    /raw/YYYYMMDD_vib.csv       — vibration (100 Hz) stream

At day rotate, the previous day's files are gzip-compressed. Bad lines
go to /raw/rejected.log (never touched by analysis).
"""

from __future__ import annotations

import csv
import gzip
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Any, TextIO

from .config import KKTC_TZ
from .validator import AgeSample, BurstSample, SlowSample, VibSample

_SLOW_HEADER = [
    "kktc_time", "millis",
    "V", "I_pzem", "P", "PF", "HZ",
    "T_fan", "T_shaft", "T_cable", "TAMB",
    # D-112: append per-field PZEM ages so downstream cross-field products
    # (P = V·I·PF) can be computed with genuine per-field synchronisation.
    # Historical rows written before this date have empty age columns and
    # readers tolerate their absence per positional access.
    "V_age_ms", "I_age_ms", "P_age_ms", "PF_age_ms", "HZ_age_ms",
]
# D-133: 250 Hz burst samples get their own daily file (different layout
# from the 100 Hz vib stream; t_ms = ms since the burst's T1 command).
_BURST_HEADER = ["kktc_time", "millis", "t_ms", "ax", "ay", "az"]
# D-156: every USB PZEM frame. pc_mono_s = time.monotonic() at reply (the
# clock serial_io stamps Arduino lines with); I is raw (calibration downstream).
_PZEM_HEADER = ["kktc_time", "pc_mono_s", "V", "I_pzem", "P", "E_Wh", "HZ", "PF", "alarm", "latency_ms"]
_VIB_HEADER = [
    "kktc_time", "millis",
    "ax1", "ay1", "az1",
    "ax2", "ay2", "az2",
]


class RawLogger:
    """Owns the two rotating raw CSVs plus /raw/rejected.log.

    Not thread-safe on its own — the caller is expected to run one writer
    per stream on the main GUI thread (via Qt signals).
    """

    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir)
        (self.base_dir / "raw").mkdir(parents=True, exist_ok=True)

        self._current_date: date = datetime.now(KKTC_TZ).date()
        self._slow_fh: TextIO | None = None
        self._vib_fh: TextIO | None = None
        self._slow_writer: Any = None   # csv.writer (not a class in typing sense)
        self._vib_writer: Any = None    # csv.writer (not a class in typing sense)
        self._rej_fh: TextIO | None = None
        self._burst_fh: TextIO | None = None      # opened on the first burst only
        self._burst_writer: Any = None
        self._pzem_fh: TextIO | None = None       # D-156: opened on the first frame
        self._pzem_writer: Any = None

        self._open_files()

    # ---- lifecycle
    def _slow_path(self, d: date) -> Path:
        return self.base_dir / "raw" / f"{d.strftime('%Y%m%d')}.csv"

    def _vib_path(self, d: date) -> Path:
        return self.base_dir / "raw" / f"{d.strftime('%Y%m%d')}_vib.csv"

    def _pzem_path(self, d: date) -> Path:
        return self.base_dir / "raw" / f"{d.strftime('%Y%m%d')}_pzem.csv"

    def _burst_path(self, d: date) -> Path:
        return self.base_dir / "raw" / f"{d.strftime('%Y%m%d')}_burst.csv"

    @staticmethod
    def _same_layout(path: Path, header: list[str]) -> Path:
        """D-162 (P5): a day file started under a different column layout
        (app updated mid-day) is never appended to — rows go to the first
        numbered sibling (YYYYMMDD.2.csv, .3 …) whose header matches or
        that does not exist yet. Readers find today's live file via
        `current_slow_path` / `current_vib_path`."""
        cand, n = path, 1
        while cand.exists():
            with cand.open(encoding="utf-8", newline="") as fh:
                if next(csv.reader(fh), None) == header:
                    return cand
            n += 1
            cand = path.with_name(f"{path.stem}.{n}{path.suffix}")
        return cand

    def _open_files(self) -> None:
        sp = self._same_layout(self._slow_path(self._current_date), _SLOW_HEADER)
        vp = self._same_layout(self._vib_path(self._current_date), _VIB_HEADER)
        self.current_slow_path, self.current_vib_path = sp, vp
        write_slow_hdr = not sp.exists()
        write_vib_hdr = not vp.exists()
        self._slow_fh = sp.open("a", encoding="utf-8", newline="")
        self._vib_fh = vp.open("a", encoding="utf-8", newline="")
        self._slow_writer = csv.writer(self._slow_fh)
        self._vib_writer = csv.writer(self._vib_fh)
        if write_slow_hdr:
            self._slow_writer.writerow(_SLOW_HEADER); self._slow_fh.flush()
        if write_vib_hdr:
            self._vib_writer.writerow(_VIB_HEADER); self._vib_fh.flush()
        self._rej_fh = (self.base_dir / "raw" / "rejected.log").open(
            "a", encoding="utf-8")

    def _rotate_if_new_day(self) -> None:
        today = datetime.now(KKTC_TZ).date()
        if today == self._current_date:
            return
        prev = self._current_date
        # close current (D-127: rejected.log too — _open_files reopens it)
        for fh in (self._slow_fh, self._vib_fh, self._rej_fh, self._burst_fh, self._pzem_fh):
            try:
                fh.flush(); fh.close()  # type: ignore[union-attr]
            except Exception:
                pass
        # gzip yesterday's files
        self._burst_fh = self._burst_writer = None
        self._pzem_fh = self._pzem_writer = None
        day = [self._slow_path(prev), self._vib_path(prev), self._burst_path(prev), self._pzem_path(prev)]
        sib = [q for b in day for q in b.parent.glob(f"{b.stem}.[0-9]*{b.suffix}")]   # D-162 siblings
        for path in day + sib:
            if path.exists() and path.stat().st_size > 0:
                gz = path.with_suffix(path.suffix + ".gz")
                try:
                    # D-126: "ab" appends a gzip member — a revisited day (clock
                    # step back across midnight) must never overwrite its .gz.
                    with path.open("rb") as src, gzip.open(gz, "ab") as dst:
                        shutil.copyfileobj(src, dst)
                    path.unlink()
                except OSError:
                    pass                # leave uncompressed rather than lose data
        self._current_date = today
        self._open_files()

    # ---- write
    def _now(self) -> str:
        return datetime.now(KKTC_TZ).isoformat(timespec="milliseconds")

    def write_slow(self, s: SlowSample, millis: int,
                    age: AgeSample | None = None) -> None:
        """Persist one slow-tick row. D-112: `age` (optional for legacy
        callers) writes per-field PZEM ages; None → empty age columns."""
        # Guard: if close() has already run (race with a Qt timer firing after
        # shutdown), silently drop the sample instead of crashing.
        if self._slow_writer is None or self._slow_fh is None or self._slow_fh.closed:
            return
        self._rotate_if_new_day()
        # D-113 Block 7 mypy fix: widen the age-column type so mypy
        # accepts both `int` (real age) and `""` (empty for legacy path).
        v_age: int | str; i_age: int | str; p_age: int | str
        pf_age: int | str; hz_age: int | str
        if age is None:
            v_age = i_age = p_age = pf_age = hz_age = ""
        else:
            v_age  = age.v_age_ms
            i_age  = age.i_age_ms
            p_age  = age.p_age_ms
            pf_age = age.pf_age_ms
            hz_age = age.hz_age_ms
        self._slow_writer.writerow([
            self._now(), millis,
            s.V, s.I_pzem, s.P, s.PF, s.HZ,
            s.T_fan, s.T_shaft, s.T_cable, s.TAMB,
            v_age, i_age, p_age, pf_age, hz_age,
        ])
        self._slow_fh.flush()

    def write_vib(self, v: VibSample, millis: int) -> None:
        # Same guard as write_slow — Qt timers may fire after close().
        if self._vib_writer is None or self._vib_fh is None or self._vib_fh.closed:
            return
        self._rotate_if_new_day()
        self._vib_writer.writerow([
            self._now(), millis,
            v.ax1, v.ay1, v.az1,
            v.ax2, v.ay2, v.az2,
        ])
        # 100 Hz — don't flush every line, but ok for a workshop tool
        if millis % 20 == 0:
            self._vib_fh.flush()

    def write_burst(self, b: BurstSample, millis: int) -> None:
        """D-133: one 250 Hz burst sample (flushed per row: ≤ 500 per burst)."""
        if self._slow_fh is None or self._slow_fh.closed:      # closed logger
            return
        self._rotate_if_new_day()
        if self._burst_writer is None:
            p = self._burst_path(self._current_date)
            new = not p.exists()
            self._burst_fh = p.open("a", encoding="utf-8", newline="")
            self._burst_writer = csv.writer(self._burst_fh)
            if new:
                self._burst_writer.writerow(_BURST_HEADER)
        self._burst_writer.writerow([self._now(), millis, b.t_ms, b.ax, b.ay, b.az])
        self._burst_fh.flush()  # type: ignore[union-attr]

    def write_pzem(self, f) -> None:
        """D-156: one USB PZEM frame (app.pzem_usb.PzemFrame), flushed per row."""
        if self._slow_fh is None or self._slow_fh.closed:      # closed logger
            return
        self._rotate_if_new_day()
        if self._pzem_writer is None:
            p = self._same_layout(self._pzem_path(self._current_date), _PZEM_HEADER)
            new = not p.exists()
            self._pzem_fh = p.open("a", encoding="utf-8", newline="")
            self._pzem_writer = csv.writer(self._pzem_fh)
            if new:
                self._pzem_writer.writerow(_PZEM_HEADER)
        self._pzem_writer.writerow([self._now(), f"{f.t_mono:.4f}", f.V, f.I, f.P, f.E_wh,
                                    f.HZ, f.PF, f.alarm, round(f.latency_ms, 1)])
        self._pzem_fh.flush()  # type: ignore[union-attr]

    def write_rejected(self, line: str, reason: str = "invalid") -> None:
        if self._rej_fh is None or self._rej_fh.closed:
            return
        self._rej_fh.write(f"{self._now()}  [{reason}]  {line!r}\n")
        self._rej_fh.flush()

    def close(self) -> None:
        for fh in (self._slow_fh, self._vib_fh, self._rej_fh, self._burst_fh, self._pzem_fh):
            try:
                fh.flush(); fh.close()  # type: ignore[union-attr]
            except Exception:
                pass
        self._burst_fh = self._burst_writer = None
        self._pzem_fh = self._pzem_writer = None
        # Null out the writers so a late Qt-timer callback bails via the
        # guard clauses in write_slow / write_vib / write_rejected.
        self._slow_writer = None
        self._vib_writer = None
        self._slow_fh = None
        self._vib_fh = None
        self._rej_fh = None

    def __enter__(self): return self
    def __exit__(self, *_): self.close()
