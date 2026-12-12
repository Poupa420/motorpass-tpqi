"""D-179: rig run 2026-10-24 16:29:55 — I_NL captured ~7 s after M1, before
NL_MIN_S (8 s). The auto-stop was only checked on the capture sample, so it
never fired and the motor ran to the 60 s safety timeout."""
from app.config import NL_MIN_S
from app.state_machine import Step
from tests.test_d136_energise_state import _s, _screen


def test_autostop_fires_once_min_runtime_passes(qapp, tmp_path, monkeypatch):
    ts, calls = _screen(tmp_path, monkeypatch)
    monkeypatch.setattr(ts, "_ask_tacho", lambda *a, **k: None, raising=False)
    ts.engine.jump_to_step(Step.HOT_NOLOAD)
    ts._start_noload()
    for k in range(30):                               # steady current, captured well before NL_MIN_S
        ts.feed_slow(_s(3.0 + 0.01 * (k % 3)))
    qapp.processEvents()
    assert ts.engine.ctx.i_nl_a is not None and ts.engine.energised     # captured, still under 8 s
    monkeypatch.setattr(ts.stopwatch, "elapsed", lambda: NL_MIN_S + 1.0)
    ts.feed_slow(_s(3.0))
    qapp.processEvents()
    assert not ts.engine.energised and calls[-1] == "M0"
