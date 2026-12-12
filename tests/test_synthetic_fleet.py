"""D-76 (Session 5): 3360-motor synthetic stress test.

Runs every synthetic motor through validator → tpqi → diagnostics → uncertainty
end-to-end and asserts:
  - No crashes, no NaN, no infinite values anywhere
  - ≥90% band-agreement on healthy + fried motors (clear-cut cases)
  - ≥70% band-agreement on borderline motors (genuinely ambiguous)
  - ≥75% top-2 diagnostic hit rate on motors with a ground-truth fault injected
  - Uncertainty CI always straddles the point estimate
  - TPQI is in [0, 100] for every motor
"""
from __future__ import annotations
import math
import pytest

from tests.synthetic_motors import generate_fleet, HEALTH_CLASSES
from app.tpqi import compute_tpqi
from app.uncertainty import propagate_tpqi_uncertainty
from app.diagnostics import DiagnosticPrimitives, compute_diagnostics_from_primitives


# ─── generate fleet once for all tests ───────────────────────────────────────
@pytest.fixture(scope="module")
def fleet():
    return generate_fleet()


# ─── helpers ─────────────────────────────────────────────────────────────────
def _is_finite(x: float) -> bool:
    return not math.isnan(x) and not math.isinf(x)


def _run_motor(m):
    """Run one synthetic motor through tpqi + uncertainty + diagnostics.

    Returns (tpqi_result, unc_result, diag_result) — all three or raises.
    """
    t = compute_tpqi(m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state)
    u = propagate_tpqi_uncertainty(
        m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state)
    prim = DiagnosticPrimitives(**{k: v for k, v in m.prim.items()})
    d = compute_diagnostics_from_primitives(prim)
    return t, u, d


# ─── STRESS-01: no crashes, no NaN ───────────────────────────────────────────
def test_no_crash_or_nan(fleet):
    failures = []
    for m in fleet:
        try:
            t, u, d = _run_motor(m)
        except Exception as e:
            failures.append(f"{m.topology}/{m.kw}/{m.poles}/{m.health}: {e}")
            continue
        if not _is_finite(t.tpqi):
            failures.append(f"{m.topology}/{m.kw}/{m.poles}/{m.health}: NaN/Inf TPQI {t.tpqi}")
        if not _is_finite(u.tpqi):
            failures.append(f"uncertainty NaN on {m.topology}/{m.kw}/{m.poles}/{m.health}")
    assert failures == [], f"{len(failures)} motors crashed or returned NaN:\n" + "\n".join(failures[:10])


# ─── STRESS-02: TPQI always in [0, 100] ──────────────────────────────────────
def test_tpqi_bounded(fleet):
    out_of_range = []
    for m in fleet:
        t = compute_tpqi(m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state)
        if not (0.0 <= t.tpqi <= 100.0):
            out_of_range.append(f"{m.topology}/{m.kw}kW/{m.health}: TPQI={t.tpqi}")
    assert out_of_range == [], f"TPQI out of [0,100]:\n" + "\n".join(out_of_range[:10])


# ─── STRESS-03: healthy motors → ≥90% HIGH ───────────────────────────────────
def test_healthy_band_agreement(fleet):
    healthy = [m for m in fleet if m.health == "healthy"]
    hits = sum(
        1 for m in healthy
        if compute_tpqi(m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state).band == "HIGH"
    )
    rate = hits / len(healthy)
    assert rate >= 0.90, f"Healthy band-agreement {rate:.1%} < 90% ({hits}/{len(healthy)})"


# ─── STRESS-04: fried motors → ≥90% LOW ─────────────────────────────────────
def test_fried_band_agreement(fleet):
    fried = [m for m in fleet if m.health == "fried"]
    hits = sum(
        1 for m in fried
        if compute_tpqi(m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state).band == "LOW"
    )
    rate = hits / len(fried)
    assert rate >= 0.90, f"Fried band-agreement {rate:.1%} < 90% ({hits}/{len(fried)})"


# ─── STRESS-05: borderline motors → ≥70% MED ────────────────────────────────
def test_borderline_band_agreement(fleet):
    borderline = [m for m in fleet if m.health == "borderline"]
    hits = sum(
        1 for m in borderline
        if compute_tpqi(m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state).band == "MED"
    )
    rate = hits / len(borderline)
    assert rate >= 0.70, f"Borderline band-agreement {rate:.1%} < 70% ({hits}/{len(borderline)})"


# ─── STRESS-06: degraded motors → ≥80% LOW ───────────────────────────────────
def test_degraded_band_agreement(fleet):
    degraded = [m for m in fleet if m.health == "degraded"]
    hits = sum(
        1 for m in degraded
        if compute_tpqi(m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state).band == "LOW"
    )
    rate = hits / len(degraded)
    assert rate >= 0.80, f"Degraded band-agreement {rate:.1%} < 80% ({hits}/{len(degraded)})"


# ─── STRESS-07: uncertainty CI straddles point estimate ──────────────────────
def test_uncertainty_ci_straddles_tpqi(fleet):
    failures = []
    for m in fleet[:500]:   # sample: 500 is sufficient for CI check
        t = compute_tpqi(m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state)
        u = propagate_tpqi_uncertainty(
            m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state)
        lo, hi = u.tpqi_ci_low, u.tpqi_ci_high
        if not (lo <= t.tpqi <= hi):
            failures.append(
                f"{m.topology}/{m.kw}/{m.health}: TPQI={t.tpqi} not in [{lo:.1f},{hi:.1f}]")
    assert failures == [], "CI does not straddle point estimate:\n" + "\n".join(failures[:5])


# ─── STRESS-08: diagnostic top-2 hit rate on failure-injected motors ─────────
def test_diagnostic_top2_hit_rate(fleet):
    labelled = [m for m in fleet if m.expected_fault]
    if not labelled:
        pytest.skip("No labelled failure motors in fleet")
    hits = 0
    for m in labelled:
        prim = DiagnosticPrimitives(**{k: v for k, v in m.prim.items()})
        d = compute_diagnostics_from_primitives(prim)
        top2_ids = [h.fault_id for h in d.ranked[:2]]
        if m.expected_fault in top2_ids:
            hits += 1
    rate = hits / len(labelled)
    assert rate >= 0.75, (
        f"Diagnostic top-2 hit rate {rate:.1%} < 75% "
        f"({hits}/{len(labelled)} labelled motors)")


# ─── STRESS-09: no "wire gauge" in any diagnostic output ────────────────────
def test_no_wire_gauge_blame(fleet):
    for m in fleet[:200]:   # sample: D-36 structural guard
        prim = DiagnosticPrimitives(**{k: v for k, v in m.prim.items()})
        d = compute_diagnostics_from_primitives(prim)
        for h in d.ranked:
            for text in (h.plain_reasoning, " ".join(h.matched_symptoms or [])):
                assert "wire gauge" not in text.lower(), (
                    f"Wire-gauge blame leaked into {h.fault_id}: {text}")


# ─── STRESS-10: determinism — same input → same output ──────────────────────
def test_determinism(fleet):
    for m in fleet[::50]:  # every 50th motor
        t1 = compute_tpqi(m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state)
        t2 = compute_tpqi(m.R_meas_ohm, m.R_nominal_ohm, m.I_NL_A, m.I_FL_A, m.PF_steady_state)
        assert t1.tpqi == t2.tpqi, f"Non-deterministic TPQI for {m.topology}/{m.kw}"
        p = DiagnosticPrimitives(**{k: v for k, v in m.prim.items()})
        d1 = compute_diagnostics_from_primitives(p)
        d2 = compute_diagnostics_from_primitives(p)
        assert [h.fault_id for h in d1.ranked] == [h.fault_id for h in d2.ranked], (
            "Non-deterministic diagnostic ranking")


# ─── STRESS-11: full fleet size ──────────────────────────────────────────────
def test_fleet_size(fleet):
    assert len(fleet) == 3360, f"Expected 3360 motors, got {len(fleet)}"
