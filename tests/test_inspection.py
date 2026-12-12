"""D-90 (PART E) — inspection + cross-check matrix tests."""
from types import SimpleNamespace

from app.inspection import (
    INSPECTION_QUESTIONS, LEGACY_ATTR_MAP,
    build_default_answers, build_inspection, compute_run_cap_delta_pct, to_ctx_dict,
)
from app.inspection_crosscheck import (
    CROSSCHECK_MATRIX, check_contradictions,
)


def test_default_answers_cover_every_question():
    d = build_default_answers()
    for q in INSPECTION_QUESTIONS:
        assert q[0] in d


def test_all_answered_true_on_defaults():
    r = build_inspection("M1", "op1", build_default_answers())
    assert r.all_answered is True
    assert r.unanswered_keys == []


def test_all_answered_false_when_key_missing():
    ans = build_default_answers()
    del ans["hand_spin"]
    r = build_inspection("M1", "op1", ans)
    assert r.all_answered is False
    assert "hand_spin" in r.unanswered_keys


def test_run_cap_delta_derived():
    r = build_inspection("M1", "op1", build_default_answers(),
                          numeric={"nameplate_run_cap_uf": 40.0,
                                   "run_cap_measured_uf": 32.0})
    assert r.run_cap_delta_pct == -20.0


def test_run_cap_delta_null_when_missing():
    assert compute_run_cap_delta_pct(None, 32.0) is None
    assert compute_run_cap_delta_pct(0.0, 32.0) is None


def test_to_ctx_dict_backfills_legacy_names():
    # PART E5 (D-90): to_ctx_dict now translates new-vocabulary answers to
    # the historical tokens the diagnostics rules match on (LEGACY_VALUE_MAP).
    a = build_default_answers()
    a["hand_spin"] = "free"          # new vocab → "smooth" legacy
    a["bearing_sound"] = "silent"    # new vocab → "quiet" legacy
    a["radial_play"] = "noticeable"  # new vocab → "yes" legacy
    r = build_inspection("M1", "op1", a)
    ctx = to_ctx_dict(r)
    assert ctx["hand_spin"] == "smooth"
    assert ctx["bearing_sound"] == "quiet"
    assert ctx["radial_play"] == "yes"
    assert set(ctx.keys()) <= set(LEGACY_ATTR_MAP.values())


# ─── Cross-check matrix ──────────────────────────────────────────────────────
def _prim(**kw):
    """DiagnosticPrimitives stand-in that supports getattr(..., None)."""
    defaults = dict(
        t_shaft_localisation_c=None, t_fan_localisation_c=None,
        t_cable_localisation_c=None, cei=None,
        burst_dominant_verdict=None, i_nl_over_i_fl=None,
        vib_band_rms_low_g=None,
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


def test_bearing_rumble_flag_when_theta_mech_silent():
    ans = build_default_answers(); ans["bearing_sound"] = "rumble"
    c = check_contradictions(ans, _prim())
    assert any("bearing_sound" in x.answer_key for x in c)
    assert any(x.kind == "answer_says_but_sensor_silent" for x in c)


def test_bearing_rumble_no_flag_when_theta_mech_high():
    ans = build_default_answers(); ans["bearing_sound"] = "rumble"
    c = check_contradictions(ans, _prim(t_shaft_localisation_c=10.0))
    assert not any(x.answer_key == "bearing_sound" and
                   x.answer_value == "rumble" for x in c)


def test_fan_missing_flag_when_cei_high():
    """Operator: fan missing → expect CEI < 0.2. If CEI reads 0.9, contradict."""
    ans = build_default_answers(); ans["fan_condition"] = "missing"
    c = check_contradictions(ans, _prim(cei=0.9))
    assert any(x.answer_key == "fan_condition" and
               x.answer_value == "missing" for x in c)


def test_switch_no_click_flag_when_i_ratio_low():
    ans = build_default_answers(); ans["centrifugal_switch_click"] = "no"
    c = check_contradictions(ans, _prim(i_nl_over_i_fl=0.30))
    assert any(x.answer_key == "centrifugal_switch_click" for x in c)


def test_matrix_covers_at_least_ten_signatures():
    """Sanity: the E2 mandate lists 10 signatures; we implement ≥ 10."""
    assert len(CROSSCHECK_MATRIX) >= 10


def test_no_contradictions_when_no_answers_selected():
    """Every answer is 'unknown' by default — no contradictions fire."""
    c = check_contradictions(build_default_answers(), _prim())
    assert c == []
