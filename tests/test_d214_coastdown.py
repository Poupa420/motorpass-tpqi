"""D-214: coast-down time from the vibration envelope (rank-only)."""
import numpy as np

from app.coastdown import coast_down, window_rms


def _signal(decay_s, frozen_after=None):
    tt = np.arange(0, 40, 0.01)
    rng = np.random.default_rng(1)
    amp = np.where(tt < 10, 0.08, 0.08 * np.clip(1 - (tt - 10) / decay_s, 0, 1))
    a = rng.normal(0, 0.002, (tt.size, 3)) + (amp * np.sin(2 * np.pi * 23 * tt))[:, None]
    if frozen_after is not None:
        a[tt >= frozen_after] = a[tt >= frozen_after][0]
    return tt, a


def test_longer_decay_gives_longer_coast_down():
    t, a = _signal(4.0); short = coast_down(t, a, 10.0, 0.0035)
    t, a = _signal(12.0); long = coast_down(t, a, 10.0, 0.0035)
    assert short.coast_s < long.coast_s and short.refused_reason is None


def test_frozen_mpu_refuses():
    t, a = _signal(8.0, frozen_after=9.0)
    r = coast_down(t, a, 10.0, 0.0035)
    assert r.coast_s is None and "frozen" in r.refused_reason


def test_no_floor_refuses_and_windows_skip_frozen():
    t, a = _signal(8.0)
    assert coast_down(t, a, 10.0, None).coast_s is None
    a[:] = 1.0
    _, v = window_rms(t, a, 0, 2)
    assert np.all(np.isnan(v))


def test_next_energise_cuts_the_search():
    t, a = _signal(20.0)
    r = coast_down(t, a, 10.0, 0.0035, t_next_on=13.0)
    assert r.coast_s is None and "within 3 s" in r.refused_reason
