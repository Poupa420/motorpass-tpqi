"""D-196 (audit L): no-load R(T) uses the hottest per-probe MEDIAN, like the
operational path — not the single hottest reading, which one TC glitch sets."""
from types import SimpleNamespace

from app.ui.test_screen import TestScreen


def test_noload_temperature_is_max_of_probe_medians():
    got = {}
    st = SimpleNamespace(
        mf=SimpleNamespace(log=lambda *_: None),
        nameplate=SimpleNamespace(has_pump=False),
        _median=TestScreen._median, _num=TestScreen._num,
        _write_uncoupled_loss=lambda name, label, v, i, pf, p, t: got.setdefault("t", t))
    rows = [[k, 230.0, 8.9, 400.0, 0.2, 40.0, 38.0, 36.0, "steady"] for k in range(25)]
    rows[10][5] = 60.0                                  # one spike on probe 1
    TestScreen._write_noload_waste_from_rows(st, rows)
    assert got["t"] == 40.0
