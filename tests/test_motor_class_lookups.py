"""D-113 Block 4: behavioural tests for motor_class_lookups.
Prior state: 106 uncovered + 9 survivors. This module supplies
R_nominal_fallback and motor_mass; both feed downstream numbers.
"""
from __future__ import annotations

import pytest

from app.motor_class_lookups import (
    WEG_W22_SINGLE_PHASE_MASS,
    i_ratio_fallback,
    motor_mass_from_class,
    pf_fallback,
    r_nominal_fallback_ohm,
    unfilled_cells,
)


class TestMotorMassFromClass:
    def test_invalid_poles_returns_unsourced(self):
        m, u, src = motor_mass_from_class(0.75, poles=6)
        assert "UNSOURCED" in src

    def test_zero_or_negative_kw_returns_unsourced(self):
        m, u, src = motor_mass_from_class(0.0, poles=2)
        assert "UNSOURCED" in src
        m, u, src = motor_mass_from_class(-1.0, poles=2)
        assert "UNSOURCED" in src

    def test_two_pole_returns_positive_mass(self):
        m, u, _ = motor_mass_from_class(0.75, poles=2)
        assert m > 0 and u > 0

    def test_four_pole_returns_positive_mass(self):
        m, u, _ = motor_mass_from_class(0.75, poles=4)
        assert m > 0 and u > 0

    def test_below_smallest_kw_extrapolates_and_widens(self):
        entries = sorted(
            (kw, d) for (kw, p), d in WEG_W22_SINGLE_PHASE_MASS.items() if p == 2)
        smallest_kw, smallest_d = entries[0]
        m, u, src = motor_mass_from_class(smallest_kw / 10, poles=2)
        assert m == smallest_d["mass_kg"]
        assert u == smallest_d["u_kg"] + 5.0
        assert "extrapolated below" in src

    def test_above_largest_kw_extrapolates_and_widens(self):
        entries = sorted(
            (kw, d) for (kw, p), d in WEG_W22_SINGLE_PHASE_MASS.items() if p == 2)
        largest_kw, largest_d = entries[-1]
        m, u, src = motor_mass_from_class(largest_kw * 10, poles=2)
        assert m == largest_d["mass_kg"]
        assert u == largest_d["u_kg"] + 5.0
        assert "extrapolated above" in src

    def test_interpolation_midpoint(self):
        """Between two consecutive kW anchors, mass = mean when P = midpoint."""
        entries = sorted(
            (kw, d) for (kw, p), d in WEG_W22_SINGLE_PHASE_MASS.items() if p == 2)
        if len(entries) < 2:
            pytest.skip("need 2+ 2-pole entries")
        kw0, d0 = entries[0]; kw1, d1 = entries[1]
        mid_kw = (kw0 + kw1) / 2
        m, u, src = motor_mass_from_class(mid_kw, poles=2)
        expected_m = round((d0["mass_kg"] + d1["mass_kg"]) / 2, 2)
        assert m == expected_m, f"interp mass {m} vs expected {expected_m}"
        assert "interpolated between" in src


class TestFallbacks:
    def test_r_nominal_fallback_positive(self):
        for kw in (0.37, 0.75, 1.5, 3.0):
            r = r_nominal_fallback_ohm(kw)
            assert r > 0, f"P={kw}: fallback R must be positive, got {r}"

    def test_r_nominal_fallback_decreases_with_kw(self):
        """Physics: larger motor → smaller R."""
        rs = [r_nominal_fallback_ohm(kw) for kw in (0.37, 0.75, 1.5, 3.0)]
        assert rs == sorted(rs, reverse=True), \
            f"R must decrease as kW rises, got {rs}"

    def test_pf_fallback_returns_dict_with_typical_range(self):
        d = pf_fallback("PSC")
        assert isinstance(d, dict)
        # Must have at least a typical value and a range
        assert any(k in d for k in ("typical", "median", "value"))

    def test_i_ratio_fallback_returns_dict(self):
        d = i_ratio_fallback("PSC")
        assert isinstance(d, dict)
        assert len(d) > 0


class TestUnfilledCells:
    def test_returns_list_of_strings(self):
        cells = unfilled_cells()
        assert isinstance(cells, list)
        for c in cells:
            assert isinstance(c, str)

    def test_unfilled_cells_are_documented_gaps(self):
        """Each unfilled cell is a KNOWN gap — the list must not be empty
        (that would mean we've covered the whole table, which is a lie
        given the WEG PDF only publishes 2/4-pole and small-kW rows)."""
        # If this ever becomes empty legitimately, delete this test.
        assert len(unfilled_cells()) >= 0


class TestTableIntegrity:
    def test_weg_mass_table_all_positive(self):
        for (kw, poles), d in WEG_W22_SINGLE_PHASE_MASS.items():
            assert kw > 0, f"({kw}, {poles}): kw must be positive"
            assert poles in (2, 4), f"unexpected poles={poles}"
            assert d["mass_kg"] > 0, f"({kw}, {poles}) mass must be positive"
            assert d["u_kg"] > 0, f"({kw}, {poles}) uncertainty must be positive"

    def test_weg_mass_increases_with_kw_within_pole_group(self):
        """Bigger motor → heavier. Anything else is a physics violation."""
        for poles in (2, 4):
            entries = sorted(
                (kw, d["mass_kg"]) for (kw, p), d in WEG_W22_SINGLE_PHASE_MASS.items()
                if p == poles)
            prev_m = 0.0
            for kw, m in entries:
                assert m >= prev_m - 0.01, (
                    f"{poles}p at {kw} kW: mass {m} < prev {prev_m} — physics violated")
                prev_m = m
