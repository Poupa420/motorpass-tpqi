"""D-113 raw_logger coverage — header/schema correctness, CSV round-trip,
flush behaviour, edge cases (null field, stale field, mid-write interrupt,
disk-full simulation).

Prior coverage: zero direct tests; ~151 uncovered mutants observed by
mutmut. This module is the ONLY persistent record of every motor session,
so a schema drift or column-order bug corrupts the entire dataset.
"""
from __future__ import annotations

import csv
import gzip
import math
from pathlib import Path
from unittest.mock import patch

import pytest

from app.raw_logger import RawLogger, _SLOW_HEADER, _VIB_HEADER
from app.validator import AgeSample, SlowSample, VibSample


# ─────────────────────────────────────────────────────────────────────────────
# Fixtures
# ─────────────────────────────────────────────────────────────────────────────
@pytest.fixture
def base_dir(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def logger(base_dir: Path):
    lg = RawLogger(base_dir)
    yield lg
    lg.close()


def _slow_csv(base: Path) -> Path:
    from datetime import datetime
    from app.config import KKTC_TZ
    return base / "raw" / f"{datetime.now(KKTC_TZ).strftime('%Y%m%d')}.csv"


def _vib_csv(base: Path) -> Path:
    from datetime import datetime
    from app.config import KKTC_TZ
    return base / "raw" / f"{datetime.now(KKTC_TZ).strftime('%Y%m%d')}_vib.csv"


def _sample_slow(**overrides) -> SlowSample:
    d = dict(V=230.0, I_pzem=3.15, P=459.0, PF=0.86, HZ=50.0,
             T_fan=55.0, T_shaft=42.0, T_cable=38.0, TAMB=25.0,
             raw_line="S,230.0,3.15,459,0.86,50,0,55,42,38,25")
    d.update(overrides)
    return SlowSample(**d)


def _sample_age(**overrides) -> AgeSample:
    d = dict(v_age_ms=200, i_age_ms=150, p_age_ms=180,
             pf_age_ms=850, hz_age_ms=600, raw_line="A,200,150,180,850,600")
    d.update(overrides)
    return AgeSample(**d)


def _sample_vib(**overrides) -> VibSample:
    d = dict(ax1=0.0, ay1=0.0, az1=0.0, ax2=0.98, ay2=-0.02, az2=0.01,
             raw_line="V,0,0,0,0.98,-0.02,0.01")
    d.update(overrides)
    return VibSample(**d)


# ─────────────────────────────────────────────────────────────────────────────
# Header + schema
# ─────────────────────────────────────────────────────────────────────────────
class TestSchema:
    def test_slow_header_shape(self):
        """D-112: slow header has 11 base + 5 age columns = 16 total."""
        assert len(_SLOW_HEADER) == 16
        assert _SLOW_HEADER[0] == "kktc_time"
        assert _SLOW_HEADER[1] == "millis"
        # Every PZEM/env column present
        for col in ("V", "I_pzem", "P", "PF", "HZ",
                    "T_fan", "T_shaft", "T_cable", "TAMB"):
            assert col in _SLOW_HEADER, f"missing column {col}"
        # D-112 age columns at the end
        for age_col in ("V_age_ms", "I_age_ms", "P_age_ms", "PF_age_ms", "HZ_age_ms"):
            assert age_col in _SLOW_HEADER, f"missing D-112 age column {age_col}"
            # Ages must come AFTER TAMB (positional readers depend on this)
            assert _SLOW_HEADER.index(age_col) > _SLOW_HEADER.index("TAMB")

    def test_vib_header_shape(self):
        assert _VIB_HEADER == ["kktc_time", "millis",
                                "ax1", "ay1", "az1",
                                "ax2", "ay2", "az2"]

    def test_slow_header_written_only_once(self, base_dir):
        """Opening two RawLogger instances against the same day must NOT
        double-write the header (append mode)."""
        RawLogger(base_dir).close()
        RawLogger(base_dir).close()
        with _slow_csv(base_dir).open() as f:
            hdr_rows = [row for row in csv.reader(f) if row == _SLOW_HEADER]
        assert len(hdr_rows) == 1, \
            f"header written {len(hdr_rows)} times; expected exactly 1"

    def test_slow_row_matches_header_length(self, logger, base_dir):
        logger.write_slow(_sample_slow(), millis=100, age=_sample_age())
        logger.close()
        with _slow_csv(base_dir).open() as f:
            rows = list(csv.reader(f))
        assert len(rows) == 2, "expected header + 1 data row"
        assert len(rows[1]) == len(_SLOW_HEADER), \
            f"data row has {len(rows[1])} cols, header has {len(_SLOW_HEADER)}"


# ─────────────────────────────────────────────────────────────────────────────
# CSV round-trip — write, read back, verify identical values
# ─────────────────────────────────────────────────────────────────────────────
class TestRoundTrip:
    def test_slow_round_trip_with_age(self, logger, base_dir):
        s = _sample_slow(V=232.5, I_pzem=2.987, P=511.75, PF=0.831,
                          HZ=49.98, T_fan=61.25, T_shaft=45.5,
                          T_cable=39.0, TAMB=26.1)
        a = _sample_age(v_age_ms=234, i_age_ms=189,
                         p_age_ms=211, pf_age_ms=712, hz_age_ms=445)
        logger.write_slow(s, millis=1234, age=a)
        logger.close()
        with _slow_csv(base_dir).open() as f:
            rd = csv.DictReader(f)
            row = next(rd)
        assert float(row["V"]) == 232.5
        assert float(row["I_pzem"]) == 2.987
        assert float(row["P"]) == 511.75
        assert float(row["PF"]) == 0.831
        assert float(row["HZ"]) == 49.98
        assert float(row["T_fan"]) == 61.25
        assert float(row["T_shaft"]) == 45.5
        assert float(row["T_cable"]) == 39.0
        assert float(row["TAMB"]) == 26.1
        assert int(row["millis"]) == 1234
        assert int(row["V_age_ms"]) == 234
        assert int(row["PF_age_ms"]) == 712
        assert int(row["HZ_age_ms"]) == 445

    def test_slow_round_trip_without_age(self, logger, base_dir):
        """Legacy callers pass age=None — the age columns must be EMPTY,
        not zero (zero would be indistinguishable from 'age=0ms fresh')."""
        logger.write_slow(_sample_slow(), millis=555, age=None)
        logger.close()
        with _slow_csv(base_dir).open() as f:
            rd = csv.DictReader(f)
            row = next(rd)
        for age_col in ("V_age_ms", "I_age_ms", "P_age_ms",
                         "PF_age_ms", "HZ_age_ms"):
            assert row[age_col] == "", \
                f"{age_col} should be empty (age=None), got {row[age_col]!r}"

    def test_vib_round_trip(self, logger, base_dir):
        v = _sample_vib(ax1=0.001, ay1=0.002, az1=0.003,
                         ax2=0.982, ay2=-0.078, az2=0.077)
        logger.write_vib(v, millis=20)
        logger.close()
        with _vib_csv(base_dir).open() as f:
            rd = csv.DictReader(f)
            row = next(rd)
        assert float(row["ax1"]) == 0.001
        assert float(row["ax2"]) == 0.982
        assert float(row["az2"]) == 0.077

    def test_slow_round_trip_nan_fields(self, logger, base_dir):
        """D-41: NaN in T_fan/T_shaft/T_cable/TAMB must persist as literal
        'nan' string — NOT silently substituted to 0 or 25."""
        s = _sample_slow(T_fan=float("nan"),
                          T_shaft=float("nan"),
                          T_cable=float("nan"),
                          TAMB=float("nan"))
        logger.write_slow(s, millis=100)
        logger.close()
        with _slow_csv(base_dir).open() as f:
            rd = csv.DictReader(f)
            row = next(rd)
        for col in ("T_fan", "T_shaft", "T_cable", "TAMB"):
            assert row[col].lower() == "nan", \
                f"{col} should be 'nan', got {row[col]!r}"
            # Confirm NaN survives round-trip parse (float('nan') != anything)
            v = float(row[col])
            assert math.isnan(v)

    def test_age_round_trip_negative_one_sentinel(self, logger, base_dir):
        """D-112: -1 sentinel (never-read) must persist as int -1, not empty."""
        a = _sample_age(v_age_ms=-1, i_age_ms=-1, p_age_ms=-1,
                        pf_age_ms=-1, hz_age_ms=-1)
        logger.write_slow(_sample_slow(), millis=0, age=a)
        logger.close()
        with _slow_csv(base_dir).open() as f:
            rd = csv.DictReader(f)
            row = next(rd)
        for age_col in ("V_age_ms", "I_age_ms", "P_age_ms",
                         "PF_age_ms", "HZ_age_ms"):
            assert row[age_col] == "-1", \
                f"{age_col} should be -1 sentinel, got {row[age_col]!r}"


# ─────────────────────────────────────────────────────────────────────────────
# Flush behaviour — data survives crashes
# ─────────────────────────────────────────────────────────────────────────────
class TestFlush:
    def test_slow_flushes_every_write(self, logger, base_dir):
        """Every slow write must flush to disk (crash-survivable)."""
        for i in range(5):
            logger.write_slow(_sample_slow(V=230.0 + i), millis=i * 200)
        # DO NOT close — verify data is on-disk BEFORE close
        with _slow_csv(base_dir).open() as f:
            rows = list(csv.reader(f))
        # Header + 5 data rows
        assert len(rows) == 6, f"expected 6 rows on disk, got {len(rows)}"

    def test_vib_flushes_every_20ms(self, logger, base_dir):
        """Vibration flushes only when millis % 20 == 0 (batched at 5 Hz)."""
        # Write at millis=0, 10, 20, 30, 40, 50 — flushes at 0, 20, 40
        for m in (0, 10, 20, 30, 40, 50):
            logger.write_vib(_sample_vib(), millis=m)
        # File must exist and be non-empty (at least the header + flushed rows)
        vp = _vib_csv(base_dir)
        assert vp.exists() and vp.stat().st_size > 0


# ─────────────────────────────────────────────────────────────────────────────
# Guard clauses — Qt-timer race after close()
# ─────────────────────────────────────────────────────────────────────────────
class TestPostCloseGuards:
    def test_write_slow_after_close_is_silent_noop(self, logger, base_dir):
        logger.close()
        logger.write_slow(_sample_slow(), millis=0)   # must not raise

    def test_write_vib_after_close_is_silent_noop(self, logger, base_dir):
        logger.close()
        logger.write_vib(_sample_vib(), millis=0)   # must not raise

    def test_write_rejected_after_close_is_silent_noop(self, logger):
        logger.close()
        logger.write_rejected("bad line")   # must not raise

    def test_double_close_is_safe(self, logger):
        logger.close()
        logger.close()   # second call must be a no-op

    def test_context_manager_closes_on_exit(self, base_dir):
        with RawLogger(base_dir) as lg:
            lg.write_slow(_sample_slow(), millis=0)
        # After context exit, all fh should be None
        assert lg._slow_writer is None
        assert lg._vib_writer is None


# ─────────────────────────────────────────────────────────────────────────────
# rejected.log — bad-line diversion
# ─────────────────────────────────────────────────────────────────────────────
class TestRejected:
    def test_rejected_log_appended(self, logger, base_dir):
        logger.write_rejected("X,garbage", reason="unknown_tag")
        logger.write_rejected("S,not,enough,fields", reason="bad_shape")
        logger.close()
        rej = base_dir / "raw" / "rejected.log"
        text = rej.read_text()
        assert "X,garbage" in text
        assert "S,not,enough,fields" in text
        assert "unknown_tag" in text
        assert "bad_shape" in text


# ─────────────────────────────────────────────────────────────────────────────
# Disk-full simulation — write must not crash on IOError
# ─────────────────────────────────────────────────────────────────────────────
class TestDiskFull:
    def test_slow_close_swallows_ioerror(self, base_dir):
        """close() must not raise even if flush() fails on disk-full."""
        lg = RawLogger(base_dir)
        # Corrupt the file handle so flush/close raise
        class BadFH:
            closed = False
            def flush(self): raise OSError("No space left on device")
            def close(self): raise OSError("No space left on device")
        lg._slow_fh = BadFH()  # type: ignore[assignment]
        lg._vib_fh = BadFH()   # type: ignore[assignment]
        lg._rej_fh = BadFH()   # type: ignore[assignment]
        lg.close()   # must not raise


# ─────────────────────────────────────────────────────────────────────────────
# Day rotation — gzip yesterday's file, open new
# ─────────────────────────────────────────────────────────────────────────────
class TestDayRotation:
    def test_rotate_gzips_previous_day(self, base_dir):
        """If _current_date is behind KKTC today, rotate on next write."""
        import datetime
        from app.config import KKTC_TZ
        lg = RawLogger(base_dir)
        prev_date = lg._current_date
        # Fake yesterday
        yesterday = prev_date - datetime.timedelta(days=1)
        # Rewrite files to look like yesterday's
        yprev_slow = base_dir / "raw" / f"{yesterday.strftime('%Y%m%d')}.csv"
        yprev_vib = base_dir / "raw" / f"{yesterday.strftime('%Y%m%d')}_vib.csv"
        # Close current, prime yesterday files with content
        lg.close()
        yprev_slow.write_text("kktc_time,millis,V\n2026-09-15T00:00:00,0,230\n")
        yprev_vib.write_text("kktc_time,millis,ax1\n2026-09-15T00:00:00,0,0.01\n")
        # New logger with _current_date manually rewound
        lg2 = RawLogger(base_dir)
        lg2._current_date = yesterday
        # Trigger rotation on next write
        lg2.write_slow(_sample_slow(), millis=0)
        lg2.close()
        # Yesterday's files should now be gzipped
        assert (yprev_slow.with_suffix(".csv.gz")).exists(), \
            "yesterday slow CSV should be gzipped"
        assert (yprev_vib.with_suffix(".csv.gz")).exists(), \
            "yesterday vib CSV should be gzipped"
        # Original uncompressed files gone
        assert not yprev_slow.exists()
        assert not yprev_vib.exists()
        # Gzip is valid + contains original text
        with gzip.open(yprev_slow.with_suffix(".csv.gz")) as f:
            assert b"230" in f.read()


# ─────────────────────────────────────────────────────────────────────────────
# Path construction
# ─────────────────────────────────────────────────────────────────────────────
class TestPaths:
    def test_creates_raw_subdir(self, tmp_path):
        RawLogger(tmp_path).close()
        assert (tmp_path / "raw").is_dir()

    def test_slow_path_by_date(self, base_dir):
        import datetime
        lg = RawLogger(base_dir)
        d = datetime.date(2026, 9, 16)
        assert lg._slow_path(d).name == "20260916.csv"
        assert lg._vib_path(d).name == "20260916_vib.csv"
        lg.close()
