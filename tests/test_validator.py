from app.validator import parse_line, SlowSample, VibSample


class TestSlow:
    def test_valid_slow(self):
        line = "S,230.1,2.65,180.4,0.42,50.02,1445,55.2,54.9,55.1,25.4,412,0.0,0"
        s = parse_line(line)
        assert isinstance(s, SlowSample)
        assert s.V == 230.1
        assert s.I_pzem == 2.65
        assert s.T_fan == 55.2

    def test_wrong_field_count(self):
        assert parse_line("S,230.1,2.65") is None

    def test_out_of_range(self):
        # V = 500 is nonsense → reject
        line = "S,500.0,2.65,180.4,0.42,50.02,1445,55.2,54.9,55.1,25.4,412,0.0,0"
        assert parse_line(line) is None

    def test_p_upper_bound_tightened_d41(self):
        """D-41 audit-fix #4: P range was (-100, 30_000). Anything up to
        30 kW passed as 'valid' even though the workshop scope is ≤ 3 kW
        SP pump motors (D-03, D-32). Tightened to (-50, 32_000) — this
        specific 25 kW anomaly (10× rated) was previously accepted."""
        line = "S,230.0,2.65,25000.0,0.42,50.02,1445,55.2,54.9,55.1,25.4,412,0.0,0"
        assert parse_line(line) is None

    def test_p_still_accepts_full_scale_bench(self):
        """The bound MUST still accept a legitimate loaded reading for the
        biggest in-scope motor: 2.2 kW × 8-turn CT at unity PF =
        17 600 W raw pre-÷N. The 20 000 W upper leaves 13 % headroom."""
        line = "S,230.0,80.0,17600.0,0.95,50.00,1445,55.2,54.9,55.1,25.4,412,0.0,0"
        assert parse_line(line) is not None

    def test_bad_number(self):
        line = "S,two thirty,2.65,180.4,0.42,50.02,1445,55.2,54.9,55.1,25.4,412,0.0,0"
        assert parse_line(line) is None

    def test_nan_thermocouple_preserves_sample(self):
        """D-41 AUDIT-FIX #1: MAX6675/DHT22 emit raw NaN on probe failure.
        Validator must accept NaN in T_fan/T_shaft/T_cable/TAMB (route to 'missing' state)
        without dropping the whole line — otherwise all the OTHER good fields
        on the same tick would be lost. Downstream code filters NaN."""
        import math
        line = "S,230.1,2.65,180.4,0.42,50.02,1445,nan,54.9,55.1,25.4,412,0.0,0"
        s = parse_line(line)
        assert isinstance(s, SlowSample)
        assert math.isnan(s.T_fan)
        assert s.T_shaft == 54.9
        # Good fields preserved (FLOW / FLOWPULSES retired per D-95)
        assert s.V == 230.1
        assert s.I_pzem == 2.65

    def test_nan_ambient_preserves_sample(self):
        """D-41 AUDIT-FIX #1: DHT22 failure emits NaN for TAMB — do NOT silently
        substitute 25 °C (was the pre-fix behavior, hid disconnected sensors)."""
        import math
        line = "S,230.1,2.65,180.4,0.42,50.02,1445,55.2,54.9,55.1,nan,412,0.0,0"
        s = parse_line(line)
        assert isinstance(s, SlowSample)
        assert math.isnan(s.TAMB)
        assert s.T_fan == 55.2  # other T fields still valid

    def test_nan_in_nontemperature_field_still_rejects(self):
        """NaN is ONLY accepted for T/TAMB fields (probe failure semantics).
        NaN in V/I/P/PF/HZ still means garbage — line is rejected."""
        line = "S,nan,2.65,180.4,0.42,50.02,1445,55.2,54.9,55.1,25.4,412,0.0,0"
        assert parse_line(line) is None


class TestVib:
    def test_valid_vib(self):
        v = parse_line("V,0.01,-0.02,1.00,0.05,-0.03,1.05")
        assert isinstance(v, VibSample)
        assert v.az2 == 1.05

    def test_out_of_range(self):
        assert parse_line("V,50.0,0,1,0,0,1") is None

    def test_ax_bound_matches_physical_2g_range(self):
        """D-41 audit-fix #7: MPU6050 default range is ±2 g. Reading of 5 g
        cannot be physically real → line rejected. Previously the ±16 g bound
        accepted anything up to 16 g as valid, masking a config mismatch."""
        assert parse_line("V,0,0,0,5.0,0,1") is None

    def test_ax_near_saturation_still_accepted(self):
        """Just under ±2 g must still pass — motor spinning up hits this
        regularly at start-up."""
        assert parse_line("V,0,0,0,1.98,-0.02,0.5") is not None

    def test_wrong_count(self):
        assert parse_line("V,0.01,-0.02,1.00") is None


class TestAge:
    """D-112 per-field PZEM age line parser."""
    def test_all_never_read(self):
        from app.validator import AgeSample
        s = parse_line("A,-1,-1,-1,-1,-1")
        assert isinstance(s, AgeSample)
        assert s.v_age_ms == -1 and s.pf_age_ms == -1
        assert s.all_fresh(threshold_ms=1000) is False

    def test_typical_running(self):
        # 400 ms since V, 300 since I, 200 since P, 800 since PF (slowest), 600 since HZ
        from app.validator import AgeSample
        s = parse_line("A,400,300,200,800,600")
        assert isinstance(s, AgeSample)
        assert s.pf_age_ms == 800  # PF is the load-bearing slow field
        assert s.all_fresh(threshold_ms=1000) is True
        assert s.all_fresh(threshold_ms=500) is False   # PF exceeds

    def test_dict_shape(self):
        from app.validator import AgeSample
        s = parse_line("A,10,20,30,40,50")
        assert isinstance(s, AgeSample)
        assert s.as_dict() == {
            "V_age_ms": 10, "I_age_ms": 20, "P_age_ms": 30,
            "PF_age_ms": 40, "HZ_age_ms": 50,
        }

    def test_wrong_count_rejected(self):
        assert parse_line("A,1,2,3") is None            # 3 fields
        assert parse_line("A,1,2,3,4,5,6") is None      # 6 fields

    def test_absurd_age_rejected(self):
        # > 10 minute → firmware clock wrap or corrupt
        assert parse_line("A,700000,0,0,0,0") is None
        assert parse_line("A,-2,0,0,0,0") is None        # only -1 is a sentinel


class TestUnknown:
    def test_unknown_tag(self):
        assert parse_line("X,1,2,3") is None

    def test_empty(self):
        assert parse_line("") is None
        assert parse_line("   ") is None


class TestVibDefectRegression:
    """D-113: guard against re-introducing the `VibSample(*axes, raw_line=line)`
    bug bomb at app/validator.py:182. If someone `*axes` again on 7 items,
    the runtime crashes with 'got multiple values for argument raw_line'."""

    def test_vib_line_construction_uses_explicit_kwargs(self):
        """Regression: verify parse_line("V,...") sets both axes AND raw_line
        correctly. Prior form `VibSample(*axes, raw_line=line)` was fragile
        because a future refactor that grew axes to 7 items would crash."""
        from app.validator import VibSample
        s = parse_line("V,0.01,0.02,0.03,0.98,-0.02,0.5")
        assert isinstance(s, VibSample)
        assert s.ax1 == 0.01 and s.ay1 == 0.02 and s.az1 == 0.03
        assert s.ax2 == 0.98 and s.ay2 == -0.02 and s.az2 == 0.5
        assert s.raw_line == "V,0.01,0.02,0.03,0.98,-0.02,0.5"

    def test_vib_rejects_seven_axes(self):
        """Extra field must be rejected BEFORE reaching the VibSample ctor —
        otherwise `*axes` with 7 items would collide with raw_line kwarg."""
        assert parse_line("V,0.01,0.02,0.03,0.98,-0.02,0.5,0.99") is None

    def test_vib_rejects_five_axes(self):
        """Missing field must also be rejected before ctor."""
        assert parse_line("V,0.01,0.02,0.03,0.98,-0.02") is None


class TestEdgeCases:
    """Edge cases that mutations tend to survive against."""

    def test_slow_whitespace_around_fields(self):
        """Tolerates ' 230.0, 3.15,' with padding spaces."""
        from app.validator import SlowSample
        s = parse_line("S, 230.0 , 3.15 , 459 , 0.86 , 50 , 0 , 55 , 42 , 38 , 25 , 0 , 0 , 0")
        assert isinstance(s, SlowSample)
        assert s.V == 230.0

    def test_slow_scientific_notation(self):
        """Tolerates float scientific notation from firmware edge cases."""
        from app.validator import SlowSample
        s = parse_line("S,2.3e2,3.15e0,459,0.86,50,0,55,42,38,25,0,0,0")
        assert isinstance(s, SlowSample)
        assert s.V == 230.0

    def test_slow_negative_i_rejected(self):
        """PZEM I range starts at 0; -1 A is impossible."""
        assert parse_line("S,230,-1,459,0.86,50,0,55,42,38,25,0,0,0") is None

    def test_slow_pf_over_one_rejected(self):
        """PF > 1.05 (PZEM tolerance) rejected."""
        assert parse_line("S,230,3.15,459,1.5,50,0,55,42,38,25,0,0,0") is None

    def test_slow_hz_zero_accepted(self):
        """Bench-idle: SSR off, PZEM reports 0 Hz. Must survive parse."""
        from app.validator import SlowSample
        s = parse_line("S,0,0,0,0,0,0,25,25,25,25,0,0,0")
        assert isinstance(s, SlowSample)
        assert s.HZ == 0.0

    def test_age_line_upper_bound_600s(self):
        """A,600000 is the max legal (10 min). A,600001 rejected."""
        assert parse_line("A,600000,0,0,0,0") is not None
        assert parse_line("A,600001,0,0,0,0") is None

    def test_burst_negative_t_rejected(self):
        """Burst t_ms is milliseconds since burst_start — must be non-negative."""
        assert parse_line("B,-1,0.1,0.2,0.3") is None

    def test_slow_only_tag_no_fields(self):
        """Just 'S' with no comma → not a valid line, but doesn't crash."""
        assert parse_line("S") is None

    def test_line_with_trailing_comma(self):
        """A stray trailing comma from an incomplete flush."""
        # This gives 13 parsed fields (empty last one filtered by validator);
        # accept or reject deterministically without crash
        result = parse_line("S,230,3.15,459,0.86,50,0,55,42,38,25,0,0,0,")
        # Deterministic outcome — the specific accept/reject depends on
        # implementation, but it MUST NOT crash
        assert result is None or hasattr(result, "V")
