"""D-126: day rotation never overwrites an existing compressed day (R7).

Rotation gzipped YYYYMMDD.csv with gzip.open(gz, "wb"): if that day's .gz
already existed — the day was revisited, e.g. an NTP step back across
midnight — the earlier compressed rows were destroyed.
"""
import gzip
from datetime import date

from app.raw_logger import RawLogger
from app.validator import SlowSample


def test_rotation_appends_to_existing_gzip(tmp_path):
    lg = RawLogger(tmp_path)
    raw = tmp_path / "raw"
    with gzip.open(raw / "20261022.csv.gz", "wt") as fh:
        fh.write("kktc_time,millis\nOLD-ROW,1\n")          # rotated earlier
    (raw / "20261022.csv").write_text("NEW-ROW,2\n")       # day reopened after a clock step
    lg._current_date = date(2026, 10, 22)
    lg.write_slow(SlowSample(230.0, 1.0, 50.0, 0.9, 50.0, 25.0, 25.0, 25.0, 24.0), 3)
    lg.close()
    with gzip.open(raw / "20261022.csv.gz", "rt") as fh:
        text = fh.read()
    assert "OLD-ROW" in text and "NEW-ROW" in text
    assert not (raw / "20261022.csv").exists()


def test_rotation_closes_the_old_rejected_log(tmp_path):
    """D-127: rotation reopened rejected.log without closing the old handle."""
    lg = RawLogger(tmp_path)
    old = lg._rej_fh
    lg._current_date = date(2026, 10, 22)
    lg.write_slow(SlowSample(230.0, 1.0, 50.0, 0.9, 50.0, 25.0, 25.0, 25.0, 24.0), 3)
    try:
        assert old is not None and old.closed
        assert lg._rej_fh is not None and not lg._rej_fh.closed
    finally:
        lg.close()


def test_d162_day_file_with_other_layout_is_not_appended_to(tmp_path):
    """P5: a black-box day file started under an older header (app updated
    mid-day) keeps its rows; new rows go to a numbered sibling."""
    import csv as _csv
    from datetime import datetime as _dt

    from app.config import KKTC_TZ
    from app.raw_logger import _SLOW_HEADER, RawLogger
    from app.validator import SlowSample
    raw = tmp_path / "raw"; raw.mkdir()
    day = raw / f"{_dt.now(KKTC_TZ):%Y%m%d}.csv"
    day.write_text("kktc_time,millis,V,I_pzem\nold,1,230,1\n")
    lg = RawLogger(tmp_path)
    lg.write_slow(SlowSample(230, 1, 1, 1, 50, 25, 25, 25, float("nan")), 5)
    lg.close()
    assert day.read_text() == "kktc_time,millis,V,I_pzem\nold,1,230,1\n"
    sib = raw / f"{day.stem}.2.csv"
    rows = list(_csv.reader(sib.open()))
    assert rows[0] == _SLOW_HEADER and len(rows) == 2 and lg.current_slow_path == sib
    lg2 = RawLogger(tmp_path)                          # same layout → same sibling, no .3
    assert lg2.current_slow_path == sib
    lg2.close()
