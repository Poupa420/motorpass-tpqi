"""D-170 (P9 remainder): the power-analysis projection equations are in the
R9 register, and their checks run the real code, not a copy of the formula."""
from app.equation_register import REGISTRY


def _by_id():
    return {v.id: v for v in (f() for f in REGISTRY)}


def test_projection_equations_registered_and_pass():
    reg = _by_id()
    for eq in ("EQ-33", "EQ-34"):
        assert eq in reg, f"{eq} missing from the register"
        assert reg[eq].all_ok, f"{eq}: {reg[eq].limit_note} | {reg[eq].indep_note}"


def test_checks_call_power_analysis(monkeypatch):
    """If the code's efficiency is wrong, EQ-33 must FAIL (not pass on hand math)."""
    import app.power_analysis as pa
    real = pa.analyse_no_load

    def broken(*a, **k):
        r = real(*a, **k)
        r.projected_efficiency = 0.99
        return r
    monkeypatch.setattr(pa, "analyse_no_load", broken)
    assert not _by_id()["EQ-33"].all_ok
