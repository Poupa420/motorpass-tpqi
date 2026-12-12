"""D-43 residential-impact module: five plain numbers per motor."""
import pytest

from app.residential_impact import (
    compute_residential_impact, dba_at_distance, dba_at_neighbour,
    KIBTEK_MARGINAL_TL_PER_KWH_DEFAULT,
    DEFAULT_ANNUAL_HOURS_KKTC_RESIDENTIAL,
    ENDORSE_EFFICIENCY_MIN, ENDORSE_DBA_NEIGHBOUR_MAX,
)


class TestSoundPropagation:
    def test_free_field_doubling_gives_6db_drop(self):
        """Point-source free-field: doubling distance → -6 dB (first-principles)."""
        assert abs(dba_at_distance(70.0, 1.0) - 70.0) < 0.1
        assert abs(dba_at_distance(70.0, 2.0) - 64.0) < 0.1     # -6.02
        assert abs(dba_at_distance(70.0, 4.0) - 58.0) < 0.1
        assert abs(dba_at_distance(70.0, 10.0) - 50.0) < 0.1

    def test_neighbour_dBA_includes_wall_TL(self):
        """15 m free field = -23.5 dB, +30 dB wall = -53.5 dB total."""
        n = dba_at_neighbour(80.0)                # dBA_1m=80, defaults
        assert abs(n - (80.0 - 23.5 - 30.0)) < 0.5

    def test_zero_distance_rejected(self):
        with pytest.raises(ValueError):
            dba_at_distance(70.0, 0.0)


class TestResidentialImpact:
    def test_healthy_motor_endorseable(self):
        r = compute_residential_impact(
            motor_input_w=800.0,
            motor_efficiency=0.75,
            dba_1m=55.0,
        )
        # Energy: 800 W × 1050 h / 1000 = 840 kWh/yr
        assert abs(r.annual_kwh - 840.0) < 0.1
        # Waste: 25 % of 840 = 210 kWh/yr
        assert abs(r.annual_wasted_kwh - 210.0) < 0.1
        # Cost: 840 × 12.092 ≈ 10 157 TL/yr
        assert abs(r.annual_cost_tl - 840 * 12.092) < 1
        # dBA at neighbour: 55 - 53.5 = 1.5 dBA (well below 30)
        assert r.dba_at_neighbour < 5.0
        assert r.endorsement == "YES"

    def test_low_efficiency_disqualifies(self):
        r = compute_residential_impact(
            motor_input_w=1000.0,
            motor_efficiency=0.50,      # below 0.60 floor
            dba_1m=55.0,
        )
        assert r.endorsement == "NO"
        assert any("efficiency" in reason for reason in r.endorsement_reasons)

    def test_loud_neighbour_disqualifies(self):
        r = compute_residential_impact(
            motor_input_w=800.0,
            motor_efficiency=0.75,
            dba_1m=90.0,                # 90 - 53.5 = 36.5 dBA at neighbour > 30
        )
        assert r.endorsement == "NO"
        assert any("neighbour" in reason for reason in r.endorsement_reasons)

    def test_missing_dba_yields_insufficient_data(self):
        r = compute_residential_impact(
            motor_input_w=800.0,
            motor_efficiency=0.75,
            dba_1m=None,
        )
        assert r.endorsement == "INSUFFICIENT_DATA"
        assert r.dba_at_neighbour is None

    def test_bad_efficiency_input_rejected(self):
        with pytest.raises(ValueError):
            compute_residential_impact(500.0, 0.0)
        with pytest.raises(ValueError):
            compute_residential_impact(500.0, 1.5)

    def test_json_roundtrip(self):
        import json
        r = compute_residential_impact(800.0, 0.75, dba_1m=55.0)
        payload = json.dumps(r.as_dict())
        back = json.loads(payload)
        assert back["endorsement"] == "YES"
        assert back["marginal_tariff_tl_per_kwh"] == KIBTEK_MARGINAL_TL_PER_KWH_DEFAULT
