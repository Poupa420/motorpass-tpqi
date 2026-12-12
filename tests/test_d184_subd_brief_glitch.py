"""D-184: a brief MPU glitch (D-181 recovers in ~0.2 s) must not discard a
whole Sub-D phase. Motors 24102026#2/#3: 28/29 and 27/29 clean windows were
thrown away by the D-176 'any failed window → None' rule."""
from tests.test_d136_energise_state import _screen


def _phase(ts, good, failed):
    ts._inst_vib_samples = [10.0 + 0.01 * k for k in range(good)]
    ts._inst_vib_failed = failed
    return ts._phase_vib()


def test_brief_glitch_keeps_the_phase(qapp, tmp_path, monkeypatch):
    ts, _ = _screen(tmp_path, monkeypatch)
    assert _phase(ts, good=2929, failed=139) is not None       # motor #2: one 0.4 s glitch


def test_latched_freeze_still_refused(qapp, tmp_path, monkeypatch):
    ts, _ = _screen(tmp_path, monkeypatch)
    assert _phase(ts, good=600, failed=2400) is None            # froze after 6 s
    assert _phase(ts, good=0, failed=0) is None                 # nothing captured
