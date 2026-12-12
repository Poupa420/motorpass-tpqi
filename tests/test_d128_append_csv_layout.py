"""D-128: rows are never appended under a different column header.

Resuming a pre-D-78 motor folder appended new 9-column rows under the legacy
10-column header (with RPM), so every reader shifted T_fan → RPM, state →
T3 … silently. Mismatched rows now go to a numbered sibling file.
"""
import csv

from app.storage import MotorFolder, MotorId

LEGACY = ["t_s", "V", "I", "P", "PF", "RPM", "T1", "T2", "T3", "state"]
CURRENT = ["t_s", "V", "I", "P", "PF", "T_fan", "T_shaft", "T_cable", "state"]


def _read(p):
    with p.open(newline="") as fh:
        return list(csv.reader(fh))


def test_mismatched_header_goes_to_a_sibling_file(tmp_path):
    mf = MotorFolder(tmp_path, MotorId.parse("23082026#2"))
    mf.append_csv("raw_noload.csv", LEGACY, [[0.1, 230, 3, 200, 0.3, 0.0, 30, 31, 32, "steady"]])
    mf.append_csv("raw_noload.csv", CURRENT, [[0.2, 231, 3, 201, 0.3, 30, 31, 32, "steady"]])
    mf.append_csv("raw_noload.csv", CURRENT, [[0.4, 232, 3, 202, 0.3, 30, 31, 32, "steady"]])
    assert _read(mf.path("raw_noload.csv")) == [LEGACY, ["0.1", "230", "3", "200", "0.3", "0.0", "30", "31", "32", "steady"]]
    assert _read(mf.path("raw_noload.2.csv")) == [CURRENT, ["0.2", "231", "3", "201", "0.3", "30", "31", "32", "steady"],
                                                  ["0.4", "232", "3", "202", "0.3", "30", "31", "32", "steady"]]
    mf.close()
    assert "different column layout" in mf.path("session_log.txt").read_text()


def test_matching_header_appends_in_place(tmp_path):
    mf = MotorFolder(tmp_path, MotorId.parse("24102026#1"))
    mf.append_csv("raw_noload.csv", CURRENT, [[0.2, 231, 3, 201, 0.3, 30, 31, 32, "steady"]])
    mf.append_csv("raw_noload.csv", CURRENT, [[0.4, 232, 3, 202, 0.3, 30, 31, 32, "steady"]])
    assert len(_read(mf.path("raw_noload.csv"))) == 3
    assert not mf.path("raw_noload.2.csv").exists()
    mf.close()
