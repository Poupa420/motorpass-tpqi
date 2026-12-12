"""D-50 (Session 2 PART A.5): every lookup cell must be filled with either
SOURCED / SECONDARY-SOURCED / DERIVED — no TO_SOURCE sentinels remaining."""
from app.motor_class_lookups import (
    SP_R_NOMINAL_LOOKUP, SP_I_RATIO_TYPICAL, SP_PF_TYPICAL,
    unfilled_cells, r_nominal, i_ratio_typical, pf_typical,
)


def test_no_to_source_cells_remain():
    assert unfilled_cells() == []


def test_every_cell_has_value_and_source():
    for table_name, table in (
        ("SP_R_NOMINAL_LOOKUP", SP_R_NOMINAL_LOOKUP),
        ("SP_I_RATIO_TYPICAL",  SP_I_RATIO_TYPICAL),
        ("SP_PF_TYPICAL",       SP_PF_TYPICAL),
    ):
        for key, cell in table.items():
            assert cell["value"] is not None, f"{table_name}{key} value=None"
            assert cell["source"], f"{table_name}{key} missing source"
            assert "TO_SOURCE" not in cell["source"], (
                f"{table_name}{key} still marked TO_SOURCE")


def test_public_api_returns_defensible_number_for_every_class():
    for t in ("psc", "cap_run", "cap_start", "split_phase"):
        for kw in (0.37, 0.55, 0.75, 1.10, 1.50, 2.20, 3.00):
            for poles in (2, 4):
                r = r_nominal(t, kw, poles)
                assert r["value"] > 0, f"R null for {t}/{kw}/{poles}"
                assert "DERIVED" in r["source"] or "SECONDARY" in r["source"] or "SOURCED" in r["source"]
            i = i_ratio_typical(t, kw)
            assert 0 < i["value"] < 1
            p = pf_typical(t, kw)
            assert 0 < p["value"] < 1
