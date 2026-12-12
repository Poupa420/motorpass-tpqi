"""D-189 (F4): the live vibration value is an approximation (EQ-36), not an
ISO 10816 velocity, so it is never coloured healthy / investigate / DANGER."""
import inspect

from tests.test_d136_energise_state import _screen


def test_vib_tile_has_no_iso_verdict(qapp, tmp_path, monkeypatch):
    ts, _ = _screen(tmp_path, monkeypatch)
    for v in (0.5, 3.0, 21.6):
        ts.feed_vib_rms(v)                          # must not raise
    src = inspect.getsource(type(ts).feed_vib_rms)
    assert "DANGER" not in src and '"healthy"' not in src and "VIB_BAND" not in src
    assert "not ISO" in src
