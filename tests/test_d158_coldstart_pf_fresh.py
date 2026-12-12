"""D-158 (P2): cold-start PF is never a held register, and "PF at 5 s"
means the reading MEASURED 5 s after current onset."""
from app.config import COLDSTART_PF_WINDOW_S
from app.state_machine import TestEngine
from app.thermal_gate import ThermalGate


def _engine(monkeypatch, clock):
    monkeypatch.setattr("app.state_machine.monotonic", lambda: clock[0])
    e = TestEngine(ThermalGate())
    e._energised_at = clock[0]
    return e


def test_stale_pf_is_not_captured(monkeypatch):
    clock = [100.0]
    e = _engine(monkeypatch, clock)
    e.feed_coldstart_sample(5.0, 0.30, 0, pf_age_ms=100, i_age_ms=100)      # onset
    while clock[0] - 100.0 < COLDSTART_PF_WINDOW_S[1] + 1:
        clock[0] += 0.2
        e.feed_coldstart_sample(5.0, 0.99, 0, pf_age_ms=4500, i_age_ms=100)  # held PF register
    assert e.ctx.pf_steady_state is None


def test_capture_uses_measurement_time_and_records_age(monkeypatch):
    clock = [100.0]
    e = _engine(monkeypatch, clock)
    e.feed_coldstart_sample(5.0, 0.30, 0, pf_age_ms=0, i_age_ms=0)
    got = None
    while got is None and clock[0] - 100.0 < 30:
        clock[0] += 0.2
        t_meas = clock[0] - 100.0 - 0.8
        # each PF arrives 800 ms after it was measured; value encodes its measured time
        got = e.feed_coldstart_sample(5.0, round(t_meas, 2), 0, pf_age_ms=800, i_age_ms=0)
    assert got is not None and abs(got - 5.0) < 0.11              # measured at ≈ 5 s, not arrived at 5 s
    assert e.ctx.pf_capture_age_ms == 800 and abs(e.ctx.pf_capture_time_s - 5.0) < 0.11


def test_stale_current_does_not_start_the_onset_clock(monkeypatch):
    clock = [100.0]
    e = _engine(monkeypatch, clock)
    e.feed_coldstart_sample(5.0, 0.3, 0, pf_age_ms=0, i_age_ms=5000)
    assert e._current_onset_at is None
