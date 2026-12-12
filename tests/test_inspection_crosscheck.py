"""D-113 Block 4: behavioural tests for inspection_crosscheck.
Prior state: 13 surviving mutants across _check_down, _check_up,
_check_value, plus 36 uncovered mutants in _check_value.

The module raises `Contradiction` records when operator answers
and sensor signals disagree. Wrong logic = missed defects.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.inspection_crosscheck import (
    CROSSCHECK_MATRIX,
    Contradiction,
    ExpectedSignature,
    _check_down,
    _check_value,
    check_contradictions,
)


# ─────────────────────────────────────────────────────────────────────────────
# _check_down — "sensor should be BELOW threshold; contradict if above"
# ─────────────────────────────────────────────────────────────────────────────
class TestCheckDown:
    def _sig(self, threshold=0.5):
        return ExpectedSignature(
            answer_key="fan_cowl_airway", answer_value="heavily_blocked",
            signal="cei", direction="down", threshold=threshold,
            plain_expected="CEI < 0.5")

    def test_none_value_returns_no_contradiction(self):
        """Absence is not disproof."""
        s = self._sig()
        assert _check_down(s, prim=SimpleNamespace(), prim_val=None) is None

    def test_below_threshold_no_contradiction(self):
        """Sensor confirms operator → no contradiction."""
        s = self._sig(threshold=0.5)
        assert _check_down(s, prim=SimpleNamespace(), prim_val=0.3) is None

    def test_above_threshold_contradicts(self):
        s = self._sig(threshold=0.5)
        c = _check_down(s, prim=SimpleNamespace(), prim_val=0.8)
        assert isinstance(c, Contradiction)
        assert c.answer_value == "heavily_blocked"
        assert c.signal == "cei"
        assert c.measured_value == 0.8
        assert c.kind == "answer_says_but_sensor_disagrees"
        assert "above threshold" in c.plain

    def test_exactly_at_threshold_no_contradiction(self):
        """Boundary: prim_val == threshold — should NOT contradict.
        Guards against the > vs >= mutation."""
        s = self._sig(threshold=0.5)
        assert _check_down(s, prim=SimpleNamespace(), prim_val=0.5) is None

    def test_no_threshold_returns_none(self):
        """No threshold defined → cannot check → no contradiction."""
        s = ExpectedSignature(
            answer_key="k", answer_value="v", signal="cei",
            direction="down", threshold=None)
        assert _check_down(s, prim=SimpleNamespace(), prim_val=1.0) is None

    def test_non_numeric_returns_none(self):
        """String value with 'down' direction — cannot compare."""
        s = self._sig()
        assert _check_down(s, prim=SimpleNamespace(), prim_val="not_a_number") is None


# ─────────────────────────────────────────────────────────────────────────────
# _check_value — categorical / string equality
# ─────────────────────────────────────────────────────────────────────────────
class TestCheckValue:
    def _sig(self, expected="unbalance"):
        return ExpectedSignature(
            answer_key="air_gap_feeler_check", answer_value="eccentric",
            signal="burst_dominant_verdict", direction="value",
            expected_value=expected,
            plain_expected="1× shaft harmonic dominant")

    def test_none_value_flags_sensor_silent(self):
        c = _check_value(self._sig(), prim=SimpleNamespace(), prim_val=None)
        assert isinstance(c, Contradiction)
        assert c.kind == "answer_says_but_sensor_silent"

    def test_matching_substring_no_contradiction(self):
        """expected='unbalance', actual='unbalance/eccentricity' → substring match."""
        c = _check_value(self._sig("unbalance"),
                         prim=SimpleNamespace(),
                         prim_val="unbalance/eccentricity 1x dominant")
        assert c is None

    def test_case_insensitive_match(self):
        c = _check_value(self._sig("unbalance"),
                         prim=SimpleNamespace(),
                         prim_val="UNBALANCE indicated")
        assert c is None

    def test_no_substring_contradicts(self):
        c = _check_value(self._sig("unbalance"),
                         prim=SimpleNamespace(),
                         prim_val="bearing_wear")
        assert isinstance(c, Contradiction)
        assert c.kind == "answer_says_but_sensor_disagrees"

    def test_no_expected_value_returns_none(self):
        """Missing expected_value → nothing to check → no contradiction."""
        s = ExpectedSignature(
            answer_key="k", answer_value="v", signal="s",
            direction="value", expected_value=None)
        assert _check_value(s, prim=SimpleNamespace(), prim_val="anything") is None

    def test_non_string_actual_returns_none(self):
        """Numeric actual + string expected → no comparison possible."""
        c = _check_value(self._sig("unbalance"),
                         prim=SimpleNamespace(), prim_val=1.5)
        assert c is None


# ─────────────────────────────────────────────────────────────────────────────
# check_contradictions — walks the matrix
# ─────────────────────────────────────────────────────────────────────────────
class TestCheckContradictions:
    def test_empty_answers_returns_empty_list(self):
        assert check_contradictions({}, SimpleNamespace()) == []

    def test_answers_not_matching_matrix_returns_empty_list(self):
        """No matrix entry matches → nothing to check → empty."""
        answers = {"fan_cowl_airway": "clear"}   # not "heavily_blocked" or "partly_blocked"
        r = check_contradictions(answers, SimpleNamespace(cei=0.9))
        # Only matches if there is a "clear" entry in the matrix — verify empty
        for sig in CROSSCHECK_MATRIX:
            if sig.answer_key == "fan_cowl_airway" and sig.answer_value == "clear":
                pytest.skip("matrix has a 'clear' entry; test assumption stale")
        assert r == []

    def test_operator_says_blocked_and_sensor_agrees_no_contradiction(self):
        answers = {"fan_cowl_airway": "heavily_blocked"}
        # CEI low → confirms the operator report
        prim = SimpleNamespace(cei=0.2)
        r = check_contradictions(answers, prim)
        # No cei-related contradiction
        assert not any(c.signal == "cei" for c in r)

    def test_operator_says_blocked_but_sensor_says_healthy_contradicts(self):
        answers = {"fan_cowl_airway": "heavily_blocked"}
        prim = SimpleNamespace(cei=0.9)   # very healthy = disagrees with heavily_blocked
        r = check_contradictions(answers, prim)
        assert any(c.signal == "cei" and c.measured_value == 0.9 for c in r), (
            f"expected a cei-contradiction; got {r}")

    def test_missing_signal_on_primitives_returns_no_crash(self):
        """primitives has no `cei` attr → getattr returns None → check_down
        returns None → no contradiction (absence is not disproof)."""
        answers = {"fan_cowl_airway": "heavily_blocked"}
        prim = SimpleNamespace()   # no cei field
        r = check_contradictions(answers, prim)
        # Should NOT raise; may or may not have contradictions depending on
        # other matrix rows that match, but the cei row is silent.
        assert isinstance(r, list)
        for c in r:
            assert c.signal != "cei"
