"""PART A — every equation in the register must pass all three R9 checks."""
from app.equation_register import REGISTRY, verify_all


def test_registry_nonempty():
    assert len(REGISTRY) >= 30


def test_all_equations_verify():
    results = verify_all()
    failures = [(r.id, r.name, r.dim_ok, r.limit_ok, r.indep_ok,
                 r.dim_note, r.limit_note, r.indep_note)
                for r in results if not r.all_ok]
    assert not failures, (
        f"{len(failures)} equation(s) failed R9 verification:\n"
        + "\n".join(f"  {f[0]} {f[1]} — dim={f[2]} lim={f[3]} ind={f[4]}\n"
                    f"    dim:   {f[5]}\n    limit: {f[6]}\n    indep: {f[7]}"
                    for f in failures))


def test_every_citation_classified():
    valid = {"VERIFIED", "SECONDARY_SOURCE_ONLY", "UNSOURCED"}
    bad = [r.id for r in verify_all() if r.source_level not in valid]
    assert not bad, f"Unclassified citations: {bad}"


def test_thermal_attribution_sum_to_zero():
    """PART D3 mandate: |Σθ| < 1e-9 always. Verified analytically in EQ-21."""
    for r in verify_all():
        if r.id == "EQ-21":
            assert r.indep_ok, r.indep_note
            return
    raise AssertionError("EQ-21 not found in registry")
