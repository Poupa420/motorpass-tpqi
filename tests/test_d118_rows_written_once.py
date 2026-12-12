"""D-118: every captured sample reaches its per-motor CSV exactly once.

Before D-118 each flush wrote the WHOLE cumulative buffer: a second cold-PF
capture, a second no-load Stop press, or an E-stop after a completed step
re-wrote rows already on disk (motor #1: 172,938 duplicate operational rows).
"""
from __future__ import annotations

import csv

from PyQt6.QtWidgets import QMessageBox

from app.corrections import CtCalibration
from app.storage import MotorFolder, MotorId, Nameplate
from app.ui.test_screen import TestScreen


def _rows(path):
    with path.open(newline="") as fh:
        return list(csv.reader(fh))[1:]


def test_each_row_written_once(qapp, tmp_path, monkeypatch):
    for name in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: None)
    mf = MotorFolder(tmp_path, MotorId.parse("24102026#8"))
    ts = TestScreen(mf, Nameplate.from_dict({}), CtCalibration())
    monkeypatch.setattr(ts, "_collect_abort_note", lambda *a, **k: None)

    cold = [[0.2 * k, 230.0, 1.0 + k, 50.0, 0.3, 25.0, 25.0, 25.0] for k in range(20)]
    ts._coldstart_rows.extend(cold[:10])
    ts._on_pf_captured(0.30)                  # attempt 1 saved
    ts._coldstart_rows.extend(cold[10:])
    ts._on_pf_captured(0.31)                  # attempt 2 saved — buffer is cumulative

    nl = [[0.2 * k, 230.0, 3.0, 200.0, 0.25, 26.0, 26.0, 26.0, "settling"] for k in range(15)]
    ts._noload_rows.extend(nl)
    ts._stop_noload()                         # no I_NL → warning, operator presses Stop again
    ts._stop_noload()
    ts._e_stop()                              # E-stop re-flushes every buffer

    assert _rows(mf.base / "raw_coldstart.csv") == [[str(x) for x in r] for r in cold]
    assert _rows(mf.base / "raw_noload.csv") == [[str(x) for x in r] for r in nl]


def test_rows_after_a_buffer_clear_are_not_skipped(qapp, tmp_path, monkeypatch):
    """A step restart clears its buffer; the next flush must write all new rows."""
    for name in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: None)
    mf = MotorFolder(tmp_path, MotorId.parse("24102026#8"))
    ts = TestScreen(mf, Nameplate.from_dict({}), CtCalibration())
    run1 = [[0.2 * k, 230.0, 3.0, 200.0, 0.25, 26.0, 26.0, 26.0, "settling"] for k in range(15)]
    run2 = [[0.2 * k, 231.0, 3.1, 210.0, 0.26, 27.0, 27.0, 27.0, "steady"] for k in range(20)]
    ts._noload_rows.extend(run1)
    ts._stop_noload()
    ts._noload_rows.clear()                   # what _start_noload does on a re-run
    ts._noload_rows.extend(run2)
    ts._stop_noload()
    assert _rows(mf.base / "raw_noload.csv") == [[str(x) for x in r] for r in run1 + run2]
