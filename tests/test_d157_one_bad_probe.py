"""D-157: one impossible probe value must not discard the whole S line."""
import math

from app.validator import parse_line


def test_open_probe_nulls_only_that_channel():
    s = parse_line("S,238.50,4.020,301.50,0.340,50.00,0.0,26.75,2046.00,27.25,nan,nan,0.00,0,0.0,0.0")
    assert s is not None and s.V == 238.5 and s.I_pzem == 4.02 and s.T_fan == 26.75
    assert math.isnan(s.T_shaft) and s.t_faults == ("T_shaft=2046.0",)


def test_bad_electrical_field_still_rejects_the_line():
    assert parse_line("S,9999,4.020,301.50,0.340,50.00,0.0,26.75,27.0,27.25,nan,nan,0.00,0,0.0,0.0") is None


def test_smoke_flags_a_plausible_but_wrong_probe(smoke_module):
    boot = ["FIRMWARE_BUILD 2026-10-24 D181",
            "FIRMWARE_CAPS DLPF_CONTINUOUS=44Hz DLPF_BURST=94Hz FLOW=off AGES=on HEARTBEAT=5000ms TAMB=removed"]
    stream = ["S,238.5,0.0,1.5,0.34,50.0,0.0,28.25,113.00,27.75,nan,nan,0.00,0,0.0,0.0", "A,100,100,100,100,100"]
    rep = smoke_module.evaluate(boot, stream)
    r = next(x for x in rep.results if x.device == "Probes agree at rest")
    assert r.passed is False and "85.25" in r.detail
