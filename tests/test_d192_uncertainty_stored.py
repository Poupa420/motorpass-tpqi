"""D-192 (M2): every tpqi.json the live app writes carries the MC + GUM
uncertainty block (one owner: uncertainty.uncertainty_block). Before, only
historical_replay computed it; the three 2026-10-24 motors had none."""
from app.state_machine import Step
from app.uncertainty import uncertainty_block
from tests.test_d136_energise_state import _screen


def test_block_has_mc_and_gum():
    u = uncertainty_block(2.2, 2.3, 3.5, 10.0, 0.22, pzem_source="usb")
    assert {"monte_carlo", "gum", "disagreement_flag"} <= set(u)
    assert u["monte_carlo"]["tpqi_ci95_low"] <= u["monte_carlo"]["tpqi_ci95_high"]
    assert u["gum"]["u_tpqi"] >= 0


def test_unscorable_inputs_refuse_with_reason():
    u = uncertainty_block(float("nan"), 2.3, 3.5, 10.0, 0.22)
    assert u.get("refused") and "monte_carlo" not in u


def test_live_tpqi_payload_includes_uncertainty(qapp, tmp_path, monkeypatch):
    ts, _ = _screen(tmp_path, monkeypatch)
    ctx = ts.engine.ctx
    ctx.r_meas_ohm, ctx.r_nominal_ohm, ctx.i_fl_a, ctx.i_nl_a, ctx.pf_steady_state = 2.2, 2.3, 10.0, 3.5, 0.22
    ts.engine._recompute_tpqi()
    assert ctx.tpqi is not None
    assert "monte_carlo" in ts._tpqi_payload()["uncertainty"]
    assert Step  # imported for parity with sibling tests
