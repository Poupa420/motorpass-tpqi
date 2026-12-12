from app.cycling_test import (
    CycleSample,
    compute_cycling,
    summarise_cycle,
)


def _c(n, inrush, pf, steady_i):
    return CycleSample(
        cycle_num=n, inrush_i_a=inrush, starting_pf_5s=pf,
        steady_i_a=steady_i, steady_pf=0.85, on_duration_s=30.0,
        housing_c_start=30.0, housing_c_end=50.0,
    )


class TestVerdict:
    def test_consistent_healthy(self):
        # <5% drift on all axes
        cycles = [_c(1, 12.0, 0.72, 8.0),
                  _c(2, 12.2, 0.71, 8.05),
                  _c(3, 11.9, 0.72, 7.95)]
        r = compute_cycling(cycles)
        assert r.verdict == "CONSISTENT"
        assert r.max_drift_pct < 5

    def test_borderline(self):
        # PF drift ~10%
        cycles = [_c(1, 12.0, 0.72, 8.0),
                  _c(2, 12.0, 0.68, 8.0),
                  _c(3, 12.0, 0.65, 8.0)]
        r = compute_cycling(cycles)
        assert r.verdict == "BORDERLINE"

    def test_degraded_start_cap(self):
        # Big PF drift → run cap suspected
        cycles = [_c(1, 12.0, 0.72, 8.0),
                  _c(2, 12.0, 0.60, 8.0),
                  _c(3, 12.0, 0.48, 8.0)]
        r = compute_cycling(cycles)
        assert r.verdict == "DEGRADED"
        assert r.starting_pf_drift_pct > 15

    def test_degraded_bearing(self):
        # Inrush dropping sharply → bearing warming lubrication
        cycles = [_c(1, 18.0, 0.72, 8.0),
                  _c(2, 14.0, 0.72, 8.0),
                  _c(3, 12.0, 0.72, 8.0)]
        r = compute_cycling(cycles)
        assert r.verdict == "DEGRADED"
        assert r.inrush_drift_pct > 15


class TestSummarise:
    def test_pick_nearest_5s(self):
        on = [{"t": t, "V": 230, "I": 8.0, "P": 1500, "PF": pf, "RPM": 1450}
              for t, pf in [(0.5, 0.5), (2.0, 0.6), (4.9, 0.71),
                             (5.5, 0.72), (10.0, 0.85), (28.0, 0.85)]]
        inrush = [{"t": 0.1, "I": 20.0, "V": 230, "P": 0, "PF": 0, "RPM": 0}]
        c = summarise_cycle(1, on, inrush, on_duration_s=28.0,
                             housing_c_start=25.0, housing_c_end=45.0,
                             start_pf_target_s=5.0, steady_tail_s=3.0)
        assert c.inrush_i_a is None         # D-143: a 200 ms inrush is not measurable with the PZEM
        assert c.starting_pf_5s == 0.71     # closest to 5s
        assert abs(c.steady_i_a - 8.0) < 0.01

    def test_empty_returns_unmeasured(self):
        c = summarise_cycle(1, [], [], 0.0, 25.0, 25.0)
        assert c.inrush_i_a is None         # D-143 (R3)
        assert c.starting_pf_5s is None
