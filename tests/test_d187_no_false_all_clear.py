"""D-187 (F2): with no fault ranked, the engine must not say 'within all
healthy bands' while a signal is out of band (motor #1: I_NL/I_FL 0.89)."""
from app.diagnostics import DiagnosticPrimitives, compute_diagnostics_from_primitives


def _p(**kw):
    base = dict(i_nl_over_i_fl=0.40, pf_steady_state=0.22, r_ratio=1.0, r_ratio_dev_pct=0.0,
                pi_band="INTACT", hand_spin="smooth", bearing_sound="quiet", vib_ratio=1.0,
                sound_ratio=1.0, cycling_drift_max_pct=1.0, has_centrifugal_switch=False,
                switch_caps_freshly_serviced="yes", radial_play="no", axial_play="no")
    base.update(kw)
    return DiagnosticPrimitives(**base)


def test_out_of_band_signal_is_named_not_called_healthy():
    r = compute_diagnostics_from_primitives(_p(i_nl_over_i_fl=0.893))
    if not r.ranked:
        assert "healthy bands" not in r.plain_text or "OUTSIDE" in r.plain_text
        assert "i_nl_over_i_fl" in r.plain_text and "NOT diagnosed" in r.plain_text


def test_genuinely_in_band_motor_may_say_so():
    r = compute_diagnostics_from_primitives(_p())
    assert not r.ranked and "OUTSIDE" not in r.plain_text
