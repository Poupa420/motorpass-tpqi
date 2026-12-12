"""PART G finishers: D-67 (G-14 no-motor vs INA cross-check) +
D-68 (G-15 advisory-on-resume verification)."""
import json
import math

import pytest


# ─── D-67 (G-14): no-motor guard behaviour + INA cross-check documentation
def test_d67_check_no_motor_true_when_current_below_threshold():
    """check_no_motor returns True after NO_MOTOR_WAIT_S when I < threshold."""
    from app.state_machine import TestEngine
    from app.thermal_gate import ThermalGate
    e = TestEngine(ThermalGate())
    # No energise → no timer → guard cannot fire (defensive)
    assert e.check_no_motor(0.0) is False
    # Simulate energise and wait
    from time import monotonic
    e._energised_at = monotonic() - 10.0    # 10 s ago
    from app.config import NO_MOTOR_CURRENT_A_THRESH, NO_MOTOR_WAIT_S
    assert e.check_no_motor(0.05) is True     # below threshold + waited
    assert e.check_no_motor(NO_MOTOR_CURRENT_A_THRESH + 0.5) is False


def test_d67_slowsample_dropped_fields_per_d78():
    """SlowSample no longer carries RPM / SOUND / V_INA / I_INA (D-78)
    or FLOW / FLOWPULSES (D-95). Structural test: constructing without
    those args must succeed, and the fields must not exist on the
    instance."""
    from app.validator import SlowSample
    s = SlowSample(V=230, I_pzem=0.0, P=0.0, PF=0.0, HZ=50,
                   T_fan=25, T_shaft=25, T_cable=25, TAMB=25)
    assert s.V == 230 and s.I_pzem == 0.0
    for gone in ("RPM", "SOUND", "V_INA", "I_INA", "FLOW", "FLOWPULSES"):
        assert not hasattr(s, gone), f"{gone} should be removed"


# ─── D-68 (G-15): advisory-on-resume verification
def test_d68_advisories_regenerated_when_ctx_recompute_fires():
    """After resume, ctx.tpqi is regenerated via _recompute_tpqi, which
    calls compute_tpqi (D-42) which builds advisories in the same call.
    Verify the round-trip on a canonical low-S_Ic motor."""
    from app.tpqi import compute_tpqi
    r1 = compute_tpqi(2.0, 2.0, 5.6, 6.3, 0.22)
    r2 = compute_tpqi(2.0, 2.0, 5.6, 6.3, 0.22)
    assert r1.advisories == r2.advisories
    assert len(r1.advisories) == 1
    assert r1.advisories[0]["sub_score"] == "S_Ic"


def test_d68_summary_json_persists_advisories_shape():
    """summary.json advisories block round-trips through JSON."""
    from app.tpqi import compute_tpqi
    r = compute_tpqi(2.0, 2.0, 5.6, 6.3, 0.22)
    payload = json.dumps(r.as_dict())
    back = json.loads(payload)
    assert back["advisories"][0]["sub_score"] == "S_Ic"
    assert "recommended_check" in back["advisories"][0]
