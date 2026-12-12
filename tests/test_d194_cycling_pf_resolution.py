"""D-194 (audit M4): one 0.01 PZEM PF step is not cycling drift.

Motor 24102026#1: starting PF 0.20, 0.20, 0.21 → EQ-14 = 4.92 % — one register
LSB (pzem_usb: PF = w[8] / 100). At PF 0.2 that single step alone is 5 %, which
would read BORDERLINE. The raw EQ-14 value is still stored; it no longer drives
max_drift_pct / the verdict when the spread is within one resolution step.
"""
from app.cycling_test import CycleSample, compute_cycling


def _c(n, pf, i=8.9):
    return CycleSample(n, None, pf, i, pf, 30.0, 43.0, 44.0)


def test_one_pf_step_is_resolution_not_drift():
    r = compute_cycling([_c(1, 0.20), _c(2, 0.20), _c(3, 0.21)])
    assert r.starting_pf_drift_pct == 4.92          # raw EQ-14 kept: 0.01 / 0.2033
    assert r.starting_pf_within_resolution is True
    assert r.max_drift_pct == 0.0                   # steady I identical
    assert r.verdict == "CONSISTENT"
    assert "resolution" in r.plain_note


def test_one_step_at_low_pf_would_otherwise_be_borderline():
    r = compute_cycling([_c(1, 0.19), _c(2, 0.20), _c(3, 0.19)])
    assert r.starting_pf_drift_pct > 5.0 and r.verdict == "CONSISTENT"


def test_two_steps_is_real_drift():
    r = compute_cycling([_c(1, 0.20), _c(2, 0.21), _c(3, 0.22)])
    assert r.starting_pf_within_resolution is False
    assert r.max_drift_pct == r.starting_pf_drift_pct and r.verdict == "BORDERLINE"
