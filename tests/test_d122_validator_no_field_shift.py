"""D-122: a slow line with empty fields is rejected, never re-aligned.

parse_line dropped empty fields before counting, so a corrupted 15-field
line with two blanks became 13 fields — a legal count — and every field
after the first blank moved one slot left (PF into P, RPM into PF, T_fan
into HZ …), all inside RANGE, so garbage was accepted as a sample.
"""
from app.validator import SlowSample, parse_line

# Exact field layout the firmware prints (engi401_rig.ino, S line: 15 fields).
GOOD = "S,230.10,1.234,250.50,0.880,50.00,0.0,25.00,26.00,27.00,24.00,512,0.00,0,0.0000,0.0000"


def test_clean_firmware_line_parses():
    s = parse_line(GOOD)
    assert isinstance(s, SlowSample)
    assert (s.V, s.I_pzem, s.P, s.PF, s.HZ, s.T_fan) == (230.10, 1.234, 250.50, 0.880, 50.00, 25.00)


def test_blank_fields_are_rejected_not_shifted():
    f = GOOD.split(",")
    f[3] = ""      # P lost
    f[5] = ""      # HZ lost
    assert parse_line(",".join(f)) is None


def test_single_blank_field_is_rejected():
    f = GOOD.split(",")
    f[2] = ""      # I lost
    assert parse_line(",".join(f)) is None
