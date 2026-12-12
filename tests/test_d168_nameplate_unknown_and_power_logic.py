"""D-168 (P4 + P9): unknown nameplate numbers are None (never 0.0 / 50 Hz),
and the power-analysis verdicts follow logically from independently
computed numbers — tests derived from the formulas, not from the code's
own output."""
import math

import pytest

from app.config import EFF_BAND_ACCEPTABLE_MIN, EFF_BAND_GOOD_MIN
from app.power_analysis import _band, analyse_loaded, analyse_no_load
from app.storage import Nameplate


def test_unknown_nameplate_numbers_are_none():
    np = Nameplate.from_dict({"manufacturer": "X", "p_rated_kw": 0.0, "i_rated_a": "",
                              "speed_rpm": None, "v_rated_v": 230})
    assert np.p_rated_kw is None and np.i_rated_a is None and np.speed_rpm is None
    assert np.f_rated_hz is None                       # was a 50 Hz stand-in
    assert np.v_rated_v == 230.0
    assert Nameplate.from_dict(np.as_dict()).p_rated_kw is None   # round-trips as null


@pytest.mark.parametrize("eff,band", [
    (EFF_BAND_GOOD_MIN, "HEALTHY"), (EFF_BAND_GOOD_MIN - 1e-9, "DEGRADED"),
    (EFF_BAND_ACCEPTABLE_MIN, "DEGRADED"), (EFF_BAND_ACCEPTABLE_MIN - 1e-9, "POOR"),
    (0.0, "POOR"), (1.0, "HEALTHY")])
def test_band_edges(eff, band):
    assert _band(eff) == band


def _r_hot(r, t, t_ref=20.0):
    return r * (t + 234.5) / (t_ref + 234.5)          # IEEE 114-2010 §5.1.5.1.1 Eq (3)


def test_no_load_projection_matches_hand_calculation():
    r = analyse_no_load(230.0, 3.0, 0.30, r_cold_ohm=2.0, i_rated_a=6.0, p_rated_kw=1.1)
    const = 230.0 * 3.0 * 0.30                          # 207 W, all loss at no load
    cu = (0.75 * 6.0) ** 2 * _r_hot(2.0, 75.0)
    out = 0.75 * 1100.0
    eff = out / (out + const + cu)
    assert math.isclose(r.projected_efficiency, round(eff, 4), abs_tol=1e-4)
    assert r.efficiency_band == _band(eff)
    assert math.isclose(r.projected_wasted_kwh_per_year, round((const + cu) * 900 / 1000.0, 1), abs_tol=0.1)
    poor = any(v.startswith("POOR") for v in r.verdicts)
    degr = any(v.startswith("DEGRADED") for v in r.verdicts)
    assert poor == (r.efficiency_band == "POOR") and degr == (r.efficiency_band == "DEGRADED")


def test_direct_pzem_power_is_preferred():
    a = analyse_no_load(230.0, 3.0, 0.30, 2.0, 6.0, 1.1, p_in_w=250.0)
    assert a.measured_no_load_input_w == 250.0
    b = analyse_no_load(230.0, 3.0, 0.30, 2.0, 6.0, 1.1, p_in_w=None)
    assert b.measured_no_load_input_w == 207.0


@pytest.mark.parametrize("kw,i", [(None, 6.0), (0.0, 6.0), (1.1, None), (1.1, 0.0)])
def test_projection_refuses_unknown_nameplate(kw, i):
    with pytest.raises(ValueError, match="INSUFFICIENT_DATA"):
        analyse_no_load(230.0, 3.0, 0.30, 2.0, i, kw)


def test_loaded_without_no_load_run_has_no_efficiency():
    r = analyse_loaded(230.0, 8.0, 0.8, r_cold_ohm=2.0, p_no_load_w=None, t_hot_c=50.0)
    assert r.efficiency is None and r.efficiency_band == "INSUFFICIENT_DATA"
    assert r.constant_loss_w is None and r.total_loss_w is None
    assert math.isclose(r.copper_loss_w, round(8.0 ** 2 * _r_hot(2.0, 50.0), 1), abs_tol=0.1)


def test_loaded_with_no_load_run_matches_hand_calculation():
    r = analyse_loaded(230.0, 8.0, 0.8, r_cold_ohm=2.0, p_no_load_w=200.0, t_hot_c=50.0)
    p_in = 230.0 * 8.0 * 0.8
    total = 8.0 ** 2 * _r_hot(2.0, 50.0) + 200.0
    assert math.isclose(r.efficiency, round((p_in - total) / p_in, 4), abs_tol=1e-4)
    assert r.efficiency_band == _band((p_in - total) / p_in)
