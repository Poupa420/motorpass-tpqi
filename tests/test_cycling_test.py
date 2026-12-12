"""D-113 Block 4: behavioural tests for cycling_test.summarise_cycle,
compute_cycling, _drift_pct, _verdict. Prior state: 18 surviving mutants.
"""
from __future__ import annotations

import pytest

from app.cycling_test import (
    CycleSample,
    _drift_pct,
    _verdict,
    compute_cycling,
    detect_cycle_trend,
    summarise_cycle,
)


class TestDriftPct:
    # D-143: "cannot compute" is None, not 0 % (R8).
    def test_empty_returns_none(self):
        assert _drift_pct([]) is None

    def test_single_returns_none(self):
        assert _drift_pct([1.0]) is None

    def test_all_none_returns_none(self):
        assert _drift_pct([None, None]) is None

    def test_mean_zero_returns_none(self):
        """Avoid divide-by-zero."""
        assert _drift_pct([1.0, -1.0]) is None

    def test_five_percent_drift(self):
        """0.95 to 1.05 with mean 1.0 → drift = 10 %."""
        assert _drift_pct([0.95, 1.00, 1.05]) == pytest.approx(10.0)

    def test_ignores_none_values(self):
        """None mixed in shouldn't distort the calculation."""
        assert _drift_pct([1.0, None, 1.1]) == \
            _drift_pct([1.0, 1.1])


class TestVerdict:
    def test_zero_drift_consistent(self):
        v, note = _verdict(0.0)
        assert v == "CONSISTENT"
        assert isinstance(note, str) and len(note) > 5

    def test_moderate_drift_borderline(self):
        from app.config import CYCLING_DRIFT_CONSISTENT_MAX_PCT
        v, _ = _verdict(CYCLING_DRIFT_CONSISTENT_MAX_PCT + 0.01)
        assert v == "BORDERLINE"

    def test_large_drift_degraded(self):
        from app.config import CYCLING_DRIFT_BORDERLINE_MAX_PCT
        v, _ = _verdict(CYCLING_DRIFT_BORDERLINE_MAX_PCT + 5)
        assert v == "DEGRADED"


class TestComputeCycling:
    def _mk(self, starting_pf, inrush, steady):
        return CycleSample(
            cycle_num=1, inrush_i_a=inrush, starting_pf_5s=starting_pf,
            steady_i_a=steady, steady_pf=0.9, on_duration_s=60.0,
            housing_c_start=25.0, housing_c_end=30.0)

    def test_no_cycles_raises(self):
        with pytest.raises(ValueError, match="no cycles"):
            compute_cycling([])

    def test_single_cycle_has_no_drift(self):
        """D-143: one cycle cannot show drift — INSUFFICIENT_DATA, not CONSISTENT."""
        r = compute_cycling([self._mk(0.5, 10.0, 3.0)])
        assert r.starting_pf_drift_pct is None
        assert r.inrush_drift_pct is None
        assert r.steady_i_drift_pct is None
        assert r.max_drift_pct is None
        assert r.verdict == "INSUFFICIENT_DATA"

    def test_max_drift_reflects_worst_field(self):
        """PF stable, inrush drifts wildly → max_drift dominated by inrush."""
        cs = [self._mk(0.5, 10.0, 3.0),
              self._mk(0.5, 15.0, 3.0),
              self._mk(0.5, 20.0, 3.0)]
        r = compute_cycling(cs)
        assert r.starting_pf_drift_pct == 0.0
        assert r.inrush_drift_pct > 0
        assert r.max_drift_pct == r.inrush_drift_pct

    def test_verdict_matches_max_drift(self):
        """The verdict should be derived from max_drift_pct, not e.g. the mean."""
        # Big steady drift, small others
        cs = [self._mk(0.5, 10.0, 3.0),
              self._mk(0.5, 10.0, 4.5),
              self._mk(0.5, 10.0, 5.0)]
        r = compute_cycling(cs)
        assert r.verdict == _verdict(r.max_drift_pct)[0]


class TestSummariseCycle:
    def test_empty_on_samples_returns_unmeasured(self):
        s = summarise_cycle(cycle_num=1, on_samples=[], inrush_samples=[],
                             on_duration_s=60.0, housing_c_start=25.0,
                             housing_c_end=30.0)
        assert isinstance(s, CycleSample)
        assert s.cycle_num == 1
        assert s.inrush_i_a is None           # D-143: not measured ≠ 0.0 (R3)
        assert s.starting_pf_5s is None
        assert s.steady_i_a is None
        assert s.housing_c_start == 25.0
        assert s.housing_c_end == 30.0

    def test_inrush_is_not_measurable_on_this_rig(self):
        """D-143: the PZEM (~1 s refresh) cannot resolve a 200 ms inrush; any
        value in the window is a held register, so inrush is None."""
        s = summarise_cycle(cycle_num=2,
                             on_samples=[{"t": 5.0, "I": 3.0, "PF": 0.5}],
                             inrush_samples=[{"I": 12.0}, {"I": 25.0}, {"I": 18.0}],
                             on_duration_s=60.0,
                             housing_c_start=25.0, housing_c_end=32.0)
        assert s.inrush_i_a is None

    def test_starting_pf_from_nearest_5s(self):
        """PF sampled at multiple times; pick the one closest to t=5s."""
        s = summarise_cycle(cycle_num=1,
                             on_samples=[
                                 {"t": 0.5, "I": 15.0, "PF": 0.1},
                                 {"t": 5.2, "I": 4.0,  "PF": 0.65},
                                 {"t": 10.0,"I": 3.5,  "PF": 0.85},
                             ],
                             inrush_samples=[{"I": 20.0}],
                             on_duration_s=60.0,
                             housing_c_start=25.0, housing_c_end=32.0)
        assert s.starting_pf_5s == 0.65

    def test_steady_from_last_3s_tail(self):
        """steady_i = mean of samples in the last steady_tail_s window."""
        samples = ([{"t": i, "I": 3.0, "PF": 0.85} for i in range(50)]
                   + [{"t": 58.0, "I": 3.5, "PF": 0.9},
                      {"t": 59.0, "I": 3.7, "PF": 0.9}])
        s = summarise_cycle(cycle_num=1,
                             on_samples=samples, inrush_samples=[{"I": 15.0}],
                             on_duration_s=60.0,
                             housing_c_start=25.0, housing_c_end=32.0)
        # Tail: t >= 60 - 3 = 57s → t=58,59 → mean = 3.6
        assert s.steady_i_a == 3.6

    def test_tail_fallback_when_no_samples_in_window(self):
        """If no on_samples have t within tail window, fall back to last 20 %."""
        samples = [{"t": 0.5, "I": 3.0, "PF": 0.85}] * 10
        s = summarise_cycle(cycle_num=1,
                             on_samples=samples, inrush_samples=[{"I": 15.0}],
                             on_duration_s=60.0,
                             housing_c_start=25.0, housing_c_end=32.0)
        assert s.steady_i_a == 3.0   # constant → mean = 3.0

    def test_returned_values_rounded(self):
        s = summarise_cycle(cycle_num=1,
                             on_samples=[{"t": 5.0, "I": 3.14159, "PF": 0.86111}],
                             inrush_samples=[{"I": 25.999}],
                             on_duration_s=60.0,
                             housing_c_start=24.999, housing_c_end=32.111)
        assert s.inrush_i_a is None           # D-143: not measurable
        # housing rounded to 1 decimal
        assert s.housing_c_start == 25.0
        assert s.housing_c_end == 32.1


class TestDetectCycleTrend:
    def test_less_than_three_returns_none(self):
        cs = [CycleSample(
            cycle_num=i, inrush_i_a=10.0, starting_pf_5s=0.5,
            steady_i_a=3.0, steady_pf=0.9, on_duration_s=60.0,
            housing_c_start=25.0, housing_c_end=30.0) for i in (1, 2)]
        assert detect_cycle_trend(cs) is None

    def test_flat_data_no_runaway(self):
        cs = [CycleSample(
            cycle_num=i, inrush_i_a=10.0, starting_pf_5s=0.5,
            steady_i_a=3.0, steady_pf=0.9, on_duration_s=60.0,
            housing_c_start=25.0, housing_c_end=30.0) for i in range(1, 4)]
        t = detect_cycle_trend(cs)
        assert t is not None
        assert t.thermal_runaway_flag is False

    def test_both_rising_flag(self):
        """Steady I AND housing_c_end both monotonically rising."""
        cs = []
        for i, (I, H) in enumerate(
            [(3.0, 30.0), (3.5, 33.0), (4.0, 36.0), (4.5, 39.0)]):
            cs.append(CycleSample(
                cycle_num=i + 1, inrush_i_a=10.0, starting_pf_5s=0.5,
                steady_i_a=I, steady_pf=0.9, on_duration_s=60.0,
                housing_c_start=25.0, housing_c_end=H))
        t = detect_cycle_trend(cs)
        assert t is not None
        assert bool(t.both_rising) is True   # np.True_ compare
