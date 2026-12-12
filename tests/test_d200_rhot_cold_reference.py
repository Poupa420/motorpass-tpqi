"""D-200: the loss split referred the cold R reading to 20 °C even when it was
taken warm. Motor 24102026#1: R = 2.2 Ω read with the housing at 35 °C — the
old code gave R_hot(37.5 °C) = 2.2·272/254.5 = 2.35 Ω (+6 %), I²R ≈ 10 W too
high and core + friction + windage ≈ 10 W too low."""
from app.power_analysis import analyse_loaded, analyse_no_load, analyse_uncoupled


def test_uncoupled_uses_the_cold_reading_temperature():
    rep = analyse_uncoupled(229.4, 8.88, 0.2, p_in_w=414.2, r_cold_ohm=2.2,
                            winding_temp_c=37.5, r_cold_temp_c=35.0)
    assert abs(rep.r_hot_ohm - 2.2 * (234.5 + 37.5) / (234.5 + 35.0)) < 1e-3
    assert rep.r_cold_temp_c == 35.0


def test_unknown_cold_temperature_still_defaults_to_20c():
    rep = analyse_uncoupled(229.4, 8.88, 0.2, p_in_w=414.2, r_cold_ohm=2.2, winding_temp_c=37.5)
    assert abs(rep.r_hot_ohm - 2.2 * 272.0 / 254.5) < 1e-3


def test_coupled_paths_accept_the_reference_temperature():
    a = analyse_no_load(230, 4.0, 0.3, r_cold_ohm=2.0, i_rated_a=8.0, p_rated_kw=1.1,
                        hot_winding_c=60.0, r_cold_temp_c=60.0)
    b = analyse_loaded(230, 7.0, 0.8, r_cold_ohm=2.0, p_no_load_w=200.0, t_hot_c=60.0, r_cold_temp_c=60.0)
    assert abs(a.r_hot_ohm - 2.0) < 1e-9 and abs(b.r_hot_ohm - 2.0) < 1e-9


def test_noload_temperature_from_csv_strings_is_used():
    """D-200: Recompute feeds CSV strings; the D-196 filter kept only int/float,
    so every temperature was dropped and the loss split silently skipped."""
    from types import SimpleNamespace

    from app.ui.test_screen import TestScreen
    got = {}
    st = SimpleNamespace(mf=SimpleNamespace(log=lambda *_: None), nameplate=SimpleNamespace(has_pump=False),
                         _median=TestScreen._median, _num=TestScreen._num,
                         _write_uncoupled_loss=lambda name, label, v, i, pf, p, t: got.setdefault("t", t))
    rows = [[str(k), "230.0", "8.9", "400.0", "0.2", "40.0", "38.0", "nan", "steady"] for k in range(25)]
    TestScreen._write_noload_waste_from_rows(st, rows)
    assert got["t"] == 40.0
