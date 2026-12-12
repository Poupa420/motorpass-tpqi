"""D-209: automatic SSR cut-off (R12) — one owner, latching."""
from app.safety_trip import (
    INRUSH_BLANK_S,
    OVER_I_FRAMES,
    OVER_T_FRAMES,
    T_TRIP_C,
    SafetyTrip,
    sweep_check,
)


def _run(trip, frames, i_n=4.6):
    """frames: (since_on_s, I, fresh, temps) → first trip reason or None."""
    for since_on, i, fresh, temps in frames:
        r = trip.check(since_on_s=since_on, i_a=i, i_fresh=fresh, temps_c=temps, i_rated_a=i_n)
        if r:
            return r
    return None


def test_inrush_is_blanked():
    t = SafetyTrip()
    frames = [(k * 0.2, 25.0, True, (30, 30, 30)) for k in range(int(INRUSH_BLANK_S / 0.2))]
    assert _run(t, frames) is None and not t.latched


def test_over_current_after_blank_trips_and_latches():
    t = SafetyTrip()
    frames = [(INRUSH_BLANK_S + 0.2 * k, 5.5, True, (30, 30, 30)) for k in range(OVER_I_FRAMES)]
    r = _run(t, frames)
    assert r and "over-current" in r and t.latched
    # latched: a healthy frame does not clear it
    assert t.check(since_on_s=20, i_a=1.0, i_fresh=True, temps_c=(30, 30, 30), i_rated_a=4.6)
    assert t.latched
    t.reset()
    assert not t.latched and t.reason is None


def test_single_spike_does_not_trip():
    t = SafetyTrip()
    frames = [(5.0, 5.5, True, (30,) * 3), (5.2, 4.0, True, (30,) * 3), (5.4, 5.5, True, (30,) * 3)]
    assert _run(t, frames) is None


def test_stale_frame_never_trips_and_never_clears_count():
    t = SafetyTrip()
    frames = [(5.0, 5.5, True, (30,) * 3)] + [(5.2, 9.9, False, (30,) * 3)] * 5
    assert _run(t, frames) is None
    assert t.check(since_on_s=5.6, i_a=5.5, i_fresh=True, temps_c=(30,) * 3, i_rated_a=4.6)


def test_over_temperature_trips_even_when_motor_starting():
    t = SafetyTrip()
    frames = [(0.2 * k, 1.0, True, (30, T_TRIP_C + 1, float("nan"))) for k in range(OVER_T_FRAMES)]
    r = _run(t, frames)
    assert r and "temperature" in r


def test_two_frame_thermocouple_glitch_does_not_trip():
    # D-209 replay: 24102026#1 operational, 481 °C for 2 frames
    t = SafetyTrip()
    frames = [(62.0, 8.8, True, (31.5, 481.25, 35.75))] * 2 + [(62.4, 8.8, True, (31.5, 32.0, 35.8))]
    assert _run(t, frames, i_n=10.0) is None


def test_nan_inputs_never_trip():
    t = SafetyTrip()
    assert t.check(since_on_s=9, i_a=float("nan"), i_fresh=True,
                   temps_c=(float("nan"),) * 3, i_rated_a=4.6) is None


def test_unknown_rated_current_refuses_to_arm():
    t = SafetyTrip()
    assert not t.armed_for(None) and not t.armed_for(0.0) and t.armed_for(4.6)


def test_sweep_check_ceiling_and_current_rise():
    assert sweep_check(v=231.0, i_a=2.0, v_ceiling=230.0, i_prev_step_a=None) is None
    k, why = sweep_check(v=233.0, i_a=2.0, v_ceiling=230.0, i_prev_step_a=None)
    assert k == "trip" and "above" in why
    assert sweep_check(v=150.0, i_a=2.04, v_ceiling=230.0, i_prev_step_a=2.0) is None
    k, why = sweep_check(v=150.0, i_a=2.2, v_ceiling=230.0, i_prev_step_a=2.0)
    assert k == "end" and "minimum-current" in why
    k, why = sweep_check(v=150.0, i_a=2.6, v_ceiling=230.0, i_prev_step_a=2.0)
    assert k == "trip" and "jumped" in why


# ─── end-to-end in the TestScreen + RelayBus (the home kettle test, simulated) ───
class _Ser:
    is_open = True

    def __init__(self):
        self.sent = []

    def write(self, b):
        self.sent.append(b.decode().strip())

    def flush(self):
        pass


class _Backend:
    def __init__(self):
        self._ser = _Ser()


def _screen(qapp, tmp_path, i_rated):
    from app.corrections import CtCalibration
    from app.relay_control import RelayBus
    from app.storage import MotorFolder, MotorId, Nameplate
    from app.ui.test_screen import TestScreen
    cal = CtCalibration(n_loops=1, a=1.0, b=0.0, unit_label="PZEM-100A #2", pzem_a_is_raw=True,
                        clamp_position="single_conductor",
                        clamp_readings=[{"pzem_a": x, "clamp_a": x, "n_loops": 1} for x in (1, 3, 8)])
    relays = RelayBus(_Backend())
    ts = TestScreen(MotorFolder(tmp_path, MotorId.parse("18112026#9")),
                    Nameplate.from_dict({"i_rated_a": i_rated}), cal, relays=relays)
    relays.interlock = ts.interlock_reason
    return ts, relays


def test_kettle_on_1A_nameplate_trips_latches_and_blocks_m1(qapp, tmp_path):
    from app.validator import SlowSample
    ts, relays = _screen(qapp, tmp_path, 1.0)
    assert relays.motor_energise() and relays.motor_on
    relays.energised_at -= INRUSH_BLANK_S + 0.1          # past the blank
    kettle = SlowSample(V=230, I_pzem=8.7, P=2000, PF=1.0, HZ=50, T_fan=25, T_shaft=25, T_cable=25, TAMB=25)
    for _ in range(OVER_I_FRAMES):
        ts.feed_slow(kettle, None)
    assert not relays.motor_on
    assert relays.backend._ser.sent[-1] == "M0"
    assert ts.safety.latched and (ts.mf.base / "trip.json").exists()
    assert not relays.motor_energise() and "SAFETY TRIP" in relays.refused_reason
    ts.reset_trip()
    assert relays.motor_energise()


def test_no_nameplate_current_refuses_m1(qapp, tmp_path):
    ts, relays = _screen(qapp, tmp_path, None)
    assert not relays.motor_energise() and "I_N unknown" in relays.refused_reason
    assert "M1" not in relays.backend._ser.sent


def test_refused_calibration_refuses_m1(qapp, tmp_path):
    from app.corrections import CtCalibration
    from app.relay_control import RelayBus
    from app.storage import MotorFolder, MotorId, Nameplate
    from app.ui.test_screen import TestScreen
    relays = RelayBus(_Backend())
    ts = TestScreen(MotorFolder(tmp_path, MotorId.parse("18112026#8")),
                    Nameplate.from_dict({"i_rated_a": 4.6}), CtCalibration(), relays=relays)
    relays.interlock = ts.interlock_reason
    assert not relays.motor_energise() and "calibration refused" in relays.refused_reason
