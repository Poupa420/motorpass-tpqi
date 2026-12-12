"""Test-engine state machine (COWORK §8).

Chain:
    Nameplate → [COLD: Resistance → Cold-start PF] → [HOT: No-load → Operational → Pump(opt)] → Done

The state machine only knows the ORDER and the GATES. It does not touch the
GUI or serial. GUI drives it by calling advance/*_captured; serial drives it
by calling feed_slow.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from time import monotonic
from typing import Any, Callable, Optional

from .config import (
    COLDSTART_PF_TARGET_S,
    COLDSTART_PF_WINDOW_S,
    NL_STEADY_I_STD_A,
    NL_STEADY_WINDOW_S,
    NO_MOTOR_CURRENT_A_THRESH,
    NO_MOTOR_WAIT_S,
    PUMP_DEADHEAD_CAP_S,
)
from .thermal_gate import ThermalGate
from .tpqi import TpqiResult, compute_tpqi, resolve_r_nominal


class Step(Enum):
    NAMEPLATE = auto()
    COLD_RESISTANCE = auto()
    COLD_PF = auto()
    COLD_PI = auto()                     # deviation D-10 — Polarisation Index
    HOT_NOLOAD = auto()
    HOT_OPERATIONAL = auto()
    HOT_CYCLING = auto()                 # deviation D-14 — 3× on/off duty test
    HOT_INSTALLATION = auto()            # Sub-Study D — anchored vs unanchored
    HOT_PUMP = auto()                    # binary valve — closed then open (D-11/D-12)
    HOT_SUB_B_EFFICIENCY = auto()        # computed from HOT_PUMP data
    DONE = auto()


@dataclass
class Capture:
    step: Step
    started_at_ms: int
    ended_at_ms: int
    values: dict = field(default_factory=dict)


@dataclass
class MotorContext:
    r_meas_ohm: Optional[float] = None
    r_nominal_ohm: Optional[float] = None
    p_rated_kw: Optional[float] = None          # D-203: for the lookup reference
    i_fl_a: Optional[float] = None
    i_nl_a: Optional[float] = None
    # D-164 (P6): every replaced I_NL, kept for audit (value + when replaced)
    i_nl_history: list = field(default_factory=list)
    pf_steady_state: Optional[float] = None
    pf_capture_time_s: Optional[float] = None       # s from CURRENT ONSET (D-31)
    pf_capture_age_ms: Optional[int] = None         # D-158: PZEM PF register age of the captured value
    pf_onset_delay_s: Optional[float] = None        # SSR→current-first-seen delay
    # No-load median RPM from the handheld tachometer (D-24). Hall sensor
    # readings continue to be logged separately in the raw CSV; this field
    # is what downstream analysis should use.
    rpm_noload: Optional[float] = None
    tpqi: Optional[TpqiResult] = None
    has_pump: bool = False
    arrived_cold: bool = False              # D-10 fast path
    pi_result: Optional[Any] = None      # PiResult, D-10
    sub_b_result: Optional[Any] = None   # SubBResult, D-11
    cycling_result: Optional[Any] = None # CyclingResult, D-14
    installation_result: Optional[Any] = None  # InstallationResult, Sub-Study D
    # D-37: DiagnosticsResult from app.diagnostics.compute_diagnostics.
    # Populated by _auto_refresh_derived_files after every test / on resume.
    diagnostics_result: Optional[Any] = None
    # D-37: operator hand-spin observations captured after no-load stops.
    # Values: "smooth" | "grinding" | "bent" | "not_checked" (default)
    hand_spin: Optional[str] = None
    # Values: "quiet" | "rumble" | "grind" | "not_checked"
    bearing_sound: Optional[str] = None
    # D-38: operator disclosure about switch / capacitor freshness. If the
    # centrifugal switch and capacitors were serviced during this rewind
    # (common in this shop), stuck_centrifugal_switch and run_capacitor_drift
    # hypotheses can be vetoed.
    # Values: "yes" | "no" | "unknown" | "not_checked"
    switch_caps_freshly_serviced: Optional[str] = None
    # D-39: operator hand-check for rotor play (with motor off, shaft accessible).
    # radial_play: rotor can be wobbled up/down inside the bore (yes = worn
    #   bearings or eccentricity; no = bearings still hold the rotor centred).
    # axial_play: rotor can slide along its shaft (some axial float is normal;
    #   excessive movement suggests thrust surface wear or missing snap ring).
    # Values: "yes" | "no" | "not_checked"
    radial_play: Optional[str] = None
    axial_play: Optional[str] = None
    skipped_pi: bool = False
    skipped_sub_b: bool = False
    skipped_cycling: bool = False
    skipped_installation: bool = False


class NoloadSteadyDetector:
    """Watches I — flags steady state when I stddev is small over a rolling
    `window_s` seconds. RPM stddev gate removed per D-78 (Hall channel dead)."""

    def __init__(self, window_s: float = NL_STEADY_WINDOW_S,
                 i_std_max: float = NL_STEADY_I_STD_A):
        self.window_s = window_s
        self.i_std_max = i_std_max
        self._buf: list[tuple[float, float]] = []       # (t, I)

    def feed(self, i_a: float) -> None:
        now = monotonic()
        self._buf.append((now, i_a))
        cutoff = now - self.window_s
        self._buf = [x for x in self._buf if x[0] >= cutoff]

    def is_steady(self) -> bool:
        if len(self._buf) < 8:                                # need ≥ ~1.6 s of data at 5 Hz
            return False
        Is = [x[1] for x in self._buf]
        return _std(Is) <= self.i_std_max


def _std(xs: list[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    return (sum((x - m) ** 2 for x in xs) / (len(xs) - 1)) ** 0.5


# ─────────────────────────────────────────────────────────────────────────────
# Main state machine
# ─────────────────────────────────────────────────────────────────────────────
class TestEngine:
    """Owns the current step + dependencies. Emits callbacks so GUI can react."""

    def __init__(self, thermal: ThermalGate,
                 on_state_change: Callable[[Step], None] = lambda s: None,
                 on_alert: Callable[[str], None] = lambda m: None,
                 on_energise:    Callable[[], None] = lambda: None,
                 on_de_energise: Callable[[], None] = lambda: None):
        self.thermal = thermal
        self.ctx = MotorContext()
        self.step = Step.NAMEPLATE
        self.captures: list[Capture] = []
        self.on_state_change = on_state_change
        self.on_alert = on_alert
        # SSR / relay hooks — every energise/de-energise transition inside the
        # state machine fires these. If unset (default no-op) nothing happens.
        self.on_energise    = on_energise
        self.on_de_energise = on_de_energise
        self._nl_detector = NoloadSteadyDetector()
        self._energised_at: Optional[float] = None
        # Cold-PF capture anchor is on ACTUAL CURRENT ONSET (D-31), not on
        # the SSR command timestamp. These get set the first time i_a rises
        # above _COLDSTART_ONSET_THRESHOLD_A during a cold-PF cycle.
        self._current_onset_at: Optional[float] = None
        self._current_onset_delay_s: Optional[float] = None
        self._pf_captured_this_energise = False
        self._pf_last_seen: Optional[tuple[float, float, Optional[int]]] = None    # (t_measured, PF, age_ms)
        self._deadhead_start: Optional[float] = None

    # ---- wrapper around thermal so we can flip the SSR at the same time ----
    def _note_energised(self) -> None:
        self.thermal.note_energised()
        try: self.on_energise()
        except Exception: pass

    def _note_de_energised(self) -> None:
        self.thermal.note_de_energised()
        try: self.on_de_energise()
        except Exception: pass

    @property
    def energised(self) -> bool:
        """D-136: True while a step this engine energised is running. The
        single answer to "is the motor on?" for every capture path."""
        return self._energised_at is not None

    def abort_energise(self) -> None:
        """D-136: stop the running step's energisation without advancing the
        step (cold-PF Cancel, no-load safety timeout / Stop without I_NL), so
        the operator can retry. Always sends the OFF, even if already off."""
        self._energised_at = None
        self._note_de_energised()

    # ---- state advance
    def _goto(self, s: Step) -> None:
        self.step = s
        self.on_state_change(s)

    def nameplate_complete(self, i_fl_a: float, r_nominal_ohm: float,
                            has_pump: bool, p_rated_kw: Optional[float] = None) -> None:
        self.ctx.i_fl_a = i_fl_a
        self.ctx.r_nominal_ohm = r_nominal_ohm
        self.ctx.p_rated_kw = p_rated_kw
        self.ctx.has_pump = has_pump
        self._goto(Step.COLD_RESISTANCE)

    # ---- COLD BLOCK
    def resistance_captured(self, r_meas_ohm: float) -> None:
        self.ctx.r_meas_ohm = r_meas_ohm
        self._goto(Step.COLD_PF)

    def edit_r_meas(self, r_meas_ohm: float) -> None:
        """Overwrite winding-R without changing the current step.
        Used when the operator clicks the checklist row to re-edit a prior
        entry after they've already moved forward."""
        self.ctx.r_meas_ohm = r_meas_ohm
        self._recompute_tpqi()



    def jump_to_step(self, target: Step) -> None:
        """Rewind (or advance) the state machine to `target`. Does NOT clear
        any captured data — the operator may just want to re-run the
        measurement; if they cancel out, the previous value is still there."""
        self._goto(target)

    def start_coldstart_pf(self) -> tuple[bool, str]:
        ok, why = self.thermal.can_start_cold()
        if not ok:
            return False, why
        self._energised_at = monotonic()
        self._current_onset_at = None       # set on first sample where I > threshold
        self._current_onset_delay_s = None  # for the report / audit
        self._pf_captured_this_energise = False
        self._pf_last_seen = None
        self._note_energised()
        return True, "OK"

    # Threshold used to detect real current onset in the cold-start capture.
    # Above the PZEM idle-noise floor (~0.05 A) but well below any real motor
    # current so the trigger fires immediately when the SSR/contactor closes.
    _COLDSTART_ONSET_THRESHOLD_A = 0.30

    def feed_coldstart_sample(self, i_a: float, pf: float, millis: int,
                              pf_age_ms: Optional[int] = None,
                              i_age_ms: Optional[int] = None) -> Optional[float]:
        """Feed samples during cold-start window. Returns captured PF once
        the sample nearest t=TARGET (default 5 s) after ACTUAL CURRENT ONSET
        is available.

        Prior behaviour anchored the 5 s window to `start_coldstart_pf()` (i.e.
        when the SSR command was sent). But there is a physical delay between
        SSR command → contactor bounce → magnetising inrush → current appearing
        on the CT (measured 1.44 s on motor 24072026#1). Anchoring to the
        button-press meant the capture happened at (5 − delay) s after real
        current onset — not what the report §5.4 specifies. We now trigger
        the timer off the first sample where I exceeds a small threshold,
        which puts the capture at exactly TARGET seconds after the motor
        actually starts drawing current. The observed delay is logged as
        `ctx.pf_onset_delay_s` for audit.

        D-158 (P2): with D-112 ages, a PF older than PZEM_FRESH_AGE_MS is not
        a candidate (a held register would be captured as "PF at 5 s"), the
        candidate's time is its MEASUREMENT time (now − age), and onset needs
        a fresh current. The captured value's age is stored. Age None =
        legacy firmware without ages (accepted, age stored as None)."""
        if self._energised_at is None or self._pf_captured_this_energise:
            return None

        # Detect current onset (once per energise cycle).
        from .config import PZEM_FRESH_AGE_MS
        def _fresh(a: Optional[int]) -> bool:
            return a is None or 0 <= a <= PZEM_FRESH_AGE_MS
        if self._current_onset_at is None:
            if i_a >= self._COLDSTART_ONSET_THRESHOLD_A and _fresh(i_age_ms):
                self._current_onset_at = monotonic()
                self._current_onset_delay_s = self._current_onset_at - self._energised_at
                self.ctx.pf_onset_delay_s = round(self._current_onset_delay_s, 3)
            else:
                return None   # still waiting for the motor to start drawing

        t_now = monotonic() - self._current_onset_at   # anchor: current onset
        t = t_now - (pf_age_ms or 0) / 1000.0           # when this PF was measured
        lo, hi = COLDSTART_PF_WINDOW_S
        if lo <= t <= hi and _fresh(pf_age_ms):
            best = self._pf_last_seen
            if best is None or abs(t - COLDSTART_PF_TARGET_S) < abs(best[0] - COLDSTART_PF_TARGET_S):
                self._pf_last_seen = (t, pf, pf_age_ms)
        if t_now > hi and self._pf_last_seen is not None:
            captured_t, captured_pf, captured_age = self._pf_last_seen
            self.ctx.pf_steady_state = captured_pf
            self.ctx.pf_capture_time_s = round(captured_t, 2)
            self.ctx.pf_capture_age_ms = captured_age
            self._pf_captured_this_energise = True
            self._recompute_tpqi()
            return captured_pf
        return None

    def stop_coldstart(self) -> None:
        self._energised_at = None
        self._note_de_energised()
        # PI test comes right after cold-PF while the motor is still cold.
        # The GUI can skip it if the operator declines.
        self._goto(Step.COLD_PI)

    # ---- COLD_PI  (deviation D-10)
    def record_pi(self, pi_result) -> None:
        self.ctx.pi_result = pi_result
        self._goto(Step.HOT_NOLOAD)

    def skip_pi(self) -> None:
        self.ctx.skipped_pi = True
        self._goto(Step.HOT_NOLOAD)

    # ---- HOT BLOCK
    def start_noload(self) -> None:
        """D-164 (P6, approved): a re-run REPLACES I_NL. The previous value is
        kept in ctx.i_nl_history (and the previous run's rows stay in
        raw_noload.csv — t_s restarts at 0 for each run), and the steady
        detector starts empty so the old run's samples cannot mix in."""
        if self.ctx.i_nl_a is not None:
            from datetime import datetime

            from .config import KKTC_TZ
            self.ctx.i_nl_history.append({
                "i_nl_a": self.ctx.i_nl_a,
                "replaced_at": datetime.now(KKTC_TZ).isoformat(timespec="seconds")})
            self.ctx.i_nl_a = None
        self._nl_detector = NoloadSteadyDetector()
        self._energised_at = monotonic()
        self._note_energised()

    def feed_noload_sample(self, i_a: float, fresh: bool = True) -> tuple[bool, Optional[float]]:
        """Returns (steady, i_nl_captured_or_None).

        D-136: only samples taken while the no-load run is energised AND the
        motor is drawing current (≥ the cold-start onset threshold) count. A
        run of zeros — idle before Start, the PZEM's current register still
        stale right after M1, or the motor after a safety stop — is "steady"
        to the std test and used to be captured as I_NL = 0.0 (R3)."""
        if self._energised_at is None or not (i_a >= self._COLDSTART_ONSET_THRESHOLD_A):
            return False, None
        # D-141: a held (stale) current register has std 0 and is "steady";
        # motor #2's live window would have captured a frozen 6.54 A.
        if not fresh:
            return False, None
        self._nl_detector.feed(i_a)
        if self._nl_detector.is_steady() and self.ctx.i_nl_a is None:
            # D-196 definition: I_NL = upper median (sorted[n // 2]) of the fresh,
            # energised I samples in the NL_STEADY_WINDOW_S window at the FIRST
            # moment their std ≤ NL_STEADY_I_STD_A. Not the run-end median: the
            # independent audit (median of the last 60 rows) differs by ~0.8 %.
            Is = sorted(x[1] for x in self._nl_detector._buf)
            i_nl = Is[len(Is) // 2]
            self.ctx.i_nl_a = i_nl
            self._recompute_tpqi()
            return True, i_nl
        return self._nl_detector.is_steady(), None

    def stop_noload(self) -> None:
        self._energised_at = None
        self._note_de_energised()
        self._goto(Step.HOT_OPERATIONAL)

    def start_operational(self) -> None:
        self._energised_at = monotonic()
        self._note_energised()

    def operational_elapsed_s(self) -> float:
        return 0.0 if self._energised_at is None else monotonic() - self._energised_at

    def stop_operational(self) -> None:
        self._energised_at = None
        self._note_de_energised()
        # Cycling test slots between operational and pump. Offered on EVERY
        # motor (operator can skip). Reverted the LOW-auto-skip per project
        # lead decision 2026-07-09: even LOW motors contribute cycling drift
        # data to the master dataset.
        self._goto(Step.HOT_CYCLING)

    # ---- HOT_CYCLING (deviation D-14) ------------------------------------
    def record_cycling(self, result) -> None:
        self.ctx.cycling_result = result
        self._goto(Step.HOT_INSTALLATION)

    def skip_cycling(self) -> None:
        self.ctx.skipped_cycling = True
        self._goto(Step.HOT_INSTALLATION)

    # ---- HOT_INSTALLATION (Sub-Study D) ---------------------------------
    # D-178 (user decision 2026-10-24): water/pump pressure is tested OFF the
    # rig — the operator logs bar + amps in the Pump Test dialog only. The
    # live HOT_PUMP / Sub-B steps are no longer part of the flow (kept in the
    # enum so archived motors still load).
    def record_installation(self, result) -> None:
        self.ctx.installation_result = result
        self._goto(Step.DONE)

    def skip_installation(self) -> None:
        self.ctx.skipped_installation = True
        self._goto(Step.DONE)

    def start_pump(self) -> None:
        self._energised_at = monotonic()
        self._deadhead_start = None
        self._note_energised()

    def note_valve_closed(self) -> None:
        self._deadhead_start = monotonic()

    def note_valve_open(self) -> None:
        self._deadhead_start = None

    def deadhead_elapsed_s(self) -> float:
        return 0.0 if self._deadhead_start is None else monotonic() - self._deadhead_start

    def deadhead_over_limit(self) -> bool:
        return self.deadhead_elapsed_s() >= PUMP_DEADHEAD_CAP_S

    def stop_pump(self) -> None:
        # D-113 Item 3 (RuleBasedStateMachine finding): only fire the
        # de-energise callback if we actually energised. Firing it
        # unconditionally telegraphed a "motor off" transition even for
        # a motor that was never on — hardware no-op but a real logic
        # bug for downstream event listeners.
        was_energised = self._energised_at is not None
        self._energised_at = None
        self._deadhead_start = None
        if was_energised:
            self._note_de_energised()
        # If we have pump data, Sub-B efficiency computes from it.
        self._goto(Step.HOT_SUB_B_EFFICIENCY)

    # ---- HOT_SUB_B_EFFICIENCY  (deviation D-11, computed from pump data)
    def record_sub_b(self, sub_b_result) -> None:
        self.ctx.sub_b_result = sub_b_result
        self._goto(Step.DONE)

    def skip_sub_b(self) -> None:
        self.ctx.skipped_sub_b = True
        self._goto(Step.DONE)

    # ---- "no motor" guard
    def check_no_motor(self, i_a: float) -> bool:
        """Return True if the motor appears NOT connected after energising."""
        if self._energised_at is None:
            return False
        t = monotonic() - self._energised_at
        return t > NO_MOTOR_WAIT_S and i_a < NO_MOTOR_CURRENT_A_THRESH

    # ---- TPQI
    def _recompute_tpqi(self) -> None:
        c = self.ctx
        if all(x is not None for x in
               (c.r_meas_ohm, c.r_nominal_ohm, c.i_nl_a, c.i_fl_a, c.pf_steady_state)):
            if not c.r_nominal_ohm:
                return
            r_nom, r_src = resolve_r_nominal(c.r_meas_ohm, c.r_nominal_ohm, c.p_rated_kw)   # D-203
            c.tpqi = compute_tpqi(c.r_meas_ohm, r_nom,  # type: ignore[arg-type]
                                  c.i_nl_a, c.i_fl_a, c.pf_steady_state)  # type: ignore[arg-type]
            c.tpqi.inputs["R_nominal_source"] = r_src
