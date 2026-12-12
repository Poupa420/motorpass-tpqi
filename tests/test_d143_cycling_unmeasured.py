"""D-143: cycling never stores an unmeasured inrush (or drift) as zero.

The PZEM refreshes current about once a second (D-21 round-robin), so it
cannot resolve a 200 ms magnetising inrush; the window held 0.0 (or a stale
register), stored as inrush_i_a = 0.0, and the "0 % inrush drift" fed the
CONSISTENT verdict. _drift_pct also turned "< 2 values" into 0 % (R8).
"""
from app.cycling_test import _drift_pct, compute_cycling, summarise_cycle


def _on(i=8.9, pf=0.23):
    return [{"t": 0.2 * k, "I": i, "PF": pf} for k in range(150)]


def test_inrush_is_not_measurable_with_the_pzem():
    c = summarise_cycle(1, _on(), [{"t": 0.1, "I": 0.0, "PF": 1.0}], 30.0, 45.0, 46.0)
    assert c.inrush_i_a is None


def test_drift_with_fewer_than_two_values_is_none():
    assert _drift_pct([None, None, None]) is None and _drift_pct([5.0]) is None
    assert _drift_pct([1.0, 1.0, 1.0]) == 0.0                      # EQ-14 unchanged


def test_verdict_uses_only_measured_drifts():
    cyc = [summarise_cycle(n, _on(8.9 + 0.05 * n), [], 30.0, 45.0, 46.0) for n in (1, 2, 3)]
    r = compute_cycling(cyc)
    assert r.inrush_drift_pct is None
    assert r.max_drift_pct == max(r.starting_pf_drift_pct, r.steady_i_drift_pct)


def test_empty_phase_is_unmeasured_not_zero():
    c = summarise_cycle(1, [], [], 0.0, 45.0, 45.0)
    assert (c.inrush_i_a, c.starting_pf_5s, c.steady_i_a, c.steady_pf) == (None, None, None, None)
    assert compute_cycling([c, c]).verdict == "INSUFFICIENT_DATA"
