"""D-191 (M1): mild operator answers are not turned into strong vetoes.
'faint_rustle' became 'quiet' (vetoes worn bearings) and 'slight' play
became 'no' (vetoes eccentricity) — the operator never said that."""
from app.inspection import LEGACY_VALUE_MAP


def test_mild_answers_pass_through():
    assert LEGACY_VALUE_MAP["bearing_sound"]["faint_rustle"] == "faint_rustle"
    assert LEGACY_VALUE_MAP["radial_play"]["slight"] == "slight"
    assert LEGACY_VALUE_MAP["axial_play"]["slight"] == "slight"


def test_clear_answers_still_map():
    assert LEGACY_VALUE_MAP["bearing_sound"]["silent"] == "quiet"
    assert LEGACY_VALUE_MAP["radial_play"]["none"] == "no"
