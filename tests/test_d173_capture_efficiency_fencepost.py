"""D-173: N rows at exactly 5 Hz span (N-1)/5 s. The expected count is
span·Hz + 1 (fence-post), so a perfect stream reads 100 %, never 125 %."""
from app.data_integrity import NOMINAL_SLOW_STREAM_HZ, _expected_rows


def test_perfect_stream_is_100_percent():
    for n in (2, 5, 6, 301, 9000):
        span = (n - 1) / NOMINAL_SLOW_STREAM_HZ
        assert _expected_rows(span) == n


def test_half_rate_is_about_50_percent():
    span = 60.0
    got = 151                       # 2.5 Hz for 60 s
    assert abs(100.0 * got / _expected_rows(span) - 50.0) < 0.5


def test_no_span_no_expectation():
    assert _expected_rows(None) == 0 and _expected_rows(0.0) == 0


def test_rated_speed_bound_covers_2_and_4_pole():
    """2-pole pumps (~2850 rpm) must not trigger the 'Double-check' warning."""
    from app.config import NAMEPLATE_BOUNDS
    lo, hi = NAMEPLATE_BOUNDS["speed_rpm"]
    for rpm in (1420.0, 2850.0, 2890.0):        # 4-pole and 2-pole nameplates
        assert lo <= rpm <= hi
    assert hi <= 120 * 50 / 2                   # never above 2-pole synchronous speed
