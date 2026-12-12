"""Rule-based diagnostic engine for the TPQI motor test rig (D-37).

Related module: app.tpqi. TPQI is a 3-proxy SCREENING INDEX (report Eq
4.18–4.22) producing S_Ra / S_Ic / S_PF sub-scores + a weighted composite
that classifies motors as LOW / MED / HIGH. It answers "did this rewind
score badly?" It does NOT answer "why?". THIS module runs alongside TPQI
and hard-codes published symptom patterns for the fault modes a single-
phase capacitor motor at this workshop can actually have, producing
ranked hypotheses with matched-symptom evidence. Neither module
supersedes the other; they answer different questions. See DEVIATIONS_LOG
D-35b + D-37 for the audit that led to keeping both.

Rules apply to signals already captured elsewhere in the app:
  • R_ratio  (from ctx.tpqi.inputs)
  • I_NL / I_FL  (from ctx.tpqi.inputs)
  • PF_coldstart  (from ctx.pf_steady_state)
  • Per-zone heating: T_fan (fan zone) / T_shaft (shaft zone) — see config.TC_LOCATIONS.
    Only T_fan and T_shaft are used as diagnostic attribution signals (D-40):
      T_fan hot → cooling deficient (fan blocked / broken)
      T_shaft hot → worn bearings (heat conducted from bearing races)
    T_cable is captured for audit but NOT used as a fault attribution signal —
    T_cable sits over the winding-cable exit path and is the natural hot spot
    on every motor (config.TC_LOCATIONS documents this baseline). Attempts
    to use T_cable elevation for fault attribution (D-37/D-38/D-39) produced
    systematic false positives on motor 24072026#1.
  • Heating slope  (from heating_operational.json)
  • Vibration ratio unanchored/anchored  (from ctx.installation_result)
  • Sound ratio unanchored/anchored  (from ctx.installation_result)
  • Cycling drift + inrush drift  (from ctx.cycling_result)
  • PI band  (from ctx.pi_result) — HEALTHY / EXCELLENT / GOOD / OVER_RANGE
    all veto shorted-turns per operator disclosure (D-39, extends D-38)
  • Operator hand-spin observation  (from ctx.hand_spin)
  • Operator bearing-sound observation  (from ctx.bearing_sound)
  • Operator rotor play checks (radial + axial, D-39)  (from ctx.radial_play,
    ctx.axial_play)
  • Capacitor µF delta % vs nameplate  (from nameplate.run_cap_delta_pct)
  • Mean mains V  (from raw_operational.csv)
  • RPM_noload  (from ctx.rpm_noload)
  • has_pump — motor delivered without a pump has no centrifugal switch in
    this shop (D-39 operator disclosure); vetoes stuck_centrifugal_switch.
  • is_noload_only — true when we only have no-load heating data. No-load
    motors thermally behave differently (no shaft load, no cooling load,
    fan spins but no back-pressure); slope thresholds are relaxed.

Design constraints from the D-30 discipline audit:
  • Every fault rule and every threshold is cited inline OR marked
    `# UNSOURCED — <reason>`. No fabricated citations.
  • Wire-gauge blame is FORBIDDEN per D-36 — user disclosure: this workshop
    never mis-gauges wire. R_ratio deviation is phrased neutrally.
  • Confidence numbers are ORDINAL RANKING AID, not calibrated
    probabilities. This is stated in `plain_reasoning` on every hypothesis.
"""

from __future__ import annotations

import csv
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional

from .config import (
    CYCLING_DRIFT_CONSISTENT_MAX_PCT,
    DIAGNOSTICS_CONFIDENCE_MIN_TO_REPORT,
    KKTC_TZ,
    OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN,
)
from .installation_test import (
    INSTALLATION_STABLE_RATIO_MAX,
)

_log = logging.getLogger("tpqi.diagnostics")


# ─────────────────────────────────────────────────────────────────────────────
# Primitives — normalised signal vector fed to every rule
# ─────────────────────────────────────────────────────────────────────────────
@dataclass
class DiagnosticPrimitives:
    """Every field Optional — partial tests still produce a report.
    `provenance` records the source of each field for auditability."""
    # Electrical
    r_ratio: Optional[float] = None            # R_meas / R_nominal
    r_ratio_dev_pct: Optional[float] = None    # 100 × |r_ratio - 1|
    i_nl_over_i_fl: Optional[float] = None     # I_NL / I_FL from ctx.tpqi.inputs
    pf_steady_state: Optional[float] = None
    v_mains_mean: Optional[float] = None       # mean V during operational
    rpm_noload: Optional[float] = None
    # Thermal (D-39: per-zone rise + per-zone localisation)
    # dT_tX_c = rise above ambient at that thermocouple (°C).
    dT_t_fan_c: Optional[float] = None            # fan-end housing (cooling zone)
    dT_t_shaft_c: Optional[float] = None            # shaft-end housing (bearing zone)
    dT_t_cable_c: Optional[float] = None            # junction-box housing (electrical zone)
    # tX_localisation_c = dT_tX − mean(other two). Positive = this zone is
    # running hotter than the others. Used by rules to attribute heat to the
    # correct subsystem.
    t_fan_localisation_c: Optional[float] = None
    t_shaft_localisation_c: Optional[float] = None
    t_cable_localisation_c: Optional[float] = None
    heating_slope_max_c_per_min: Optional[float] = None
    is_noload_only: Optional[bool] = None      # D-39: no operational heating file
    # Mechanical
    vib_ratio: Optional[float] = None          # Sub-D unanchored / anchored
    sound_ratio: Optional[float] = None
    # D-89 (PART C3 / C6 / C8) — vibration metrics + burst FFT primitives.
    # Populated from vibration_metrics.json / burst_analysis.json when
    # produced by PART C3 / C6 modules. Rules using these are wired in PART L.
    vib_broadband_rms_g: Optional[float] = None
    vib_crest_factor: Optional[float] = None
    vib_kurtosis: Optional[float] = None
    vib_band_rms_low_g: Optional[float] = None        # 0.5-5 Hz mounting band
    vib_band_rms_mid_g: Optional[float] = None        # 5-20 Hz general
    vib_velocity_rms_mms: Optional[float] = None      # ISO caveat, integrated
    burst_dominant_verdict: Optional[str] = None      # from burst_analysis
    # Cycling
    cycling_drift_max_pct: Optional[float] = None
    cycling_inrush_drift_pct: Optional[float] = None
    # Insulation
    pi_band: Optional[str] = None
    # Capacitor
    cap_delta_run_pct: Optional[float] = None  # nameplate vs measured µF, %
    # Operator observations (D-37)
    hand_spin: Optional[str] = None            # smooth | grinding | bent | not_checked
    bearing_sound: Optional[str] = None        # quiet | rumble | grind | not_checked
    # D-38: was the centrifugal switch and capacitor recently replaced /
    # freshly serviced during this rewind? "yes" vetoes stuck_switch + cap_drift.
    switch_caps_freshly_serviced: Optional[str] = None  # yes | no | unknown | not_checked
    # D-39: rotor play hand-checks (motor stopped, shaft accessible).
    radial_play: Optional[str] = None          # yes | no | not_checked
    axial_play: Optional[str] = None           # yes | no | not_checked
    # D-39: motor delivered without a pump → no centrifugal switch in this shop.
    has_pump: Optional[bool] = None
    # D-186: from inspection topology — True for cap-start / cap-start-cap-run /
    # split-phase, False for PSC, None when unknown (no veto on unknown, R8).
    has_centrifugal_switch: Optional[bool] = None
    # Audit
    provenance: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return asdict(self)


# ─────────────────────────────────────────────────────────────────────────────
# Rule primitives
# ─────────────────────────────────────────────────────────────────────────────
class Direction(str, Enum):
    UP = "UP"        # actual > healthy band upper edge
    DOWN = "DOWN"    # actual < healthy band lower edge
    EQ = "EQ"        # actual matches a specific string / value


@dataclass(frozen=True)
class SymptomRule:
    primitive: str          # DiagnosticPrimitives field name
    direction: Direction
    weight: int             # 1 (WEAK) | 2 (MODERATE) | 3 (STRONG)
    reason: str             # human explanation for the ledger
    citation: str           # source tag — verbatim quote or "# UNSOURCED"
    # Optional operator-observation match (for hand_spin, bearing_sound, pi_band)
    equals: Optional[str] = None
    # Optional numeric threshold that OVERRIDES the default healthy band
    threshold: Optional[float] = None


@dataclass(frozen=True)
class ExclusionRule:
    primitive: str
    condition: str          # human-readable
    veto: bool              # True → zero the confidence; False → −20
    citation: str
    # equals matches on direct == with the primitive value (works for str
    # AND bool — has_pump is a bool primitive per D-39).
    equals: object = None
    threshold: Optional[float] = None
    direction: Optional[Direction] = None


@dataclass(frozen=True)
class FaultSignature:
    fault_id: str
    display_name: str
    subsystem: str          # electrical | mechanical | thermal | hydraulic | insulation | supply
    symptoms: tuple = ()
    exclusions: tuple = ()
    coherence_min_symptoms: int = 1
    citation_summary: str = ""


@dataclass
class Hypothesis:
    fault_id: str
    display_name: str
    subsystem: str
    confidence: float                    # 0..100 ORDINAL
    matched_symptoms: list = field(default_factory=list)
    exclusions_applied: list = field(default_factory=list)
    plain_reasoning: str = ""
    citations: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class DiagnosticsResult:
    ranked: list                         # list of Hypothesis (sorted desc)
    primitives: DiagnosticPrimitives
    tpqi_snapshot: Optional[dict] = None
    plain_text: str = ""
    engine_version: str = "1.0"
    dated: str = ""

    def __post_init__(self):
        if not self.dated:
            self.dated = datetime.now(KKTC_TZ).isoformat(timespec="seconds")

    def as_dict(self) -> dict:
        return {
            "engine_version": self.engine_version,
            "dated": self.dated,
            "ranked": [h.as_dict() for h in self.ranked],
            "primitives": self.primitives.as_dict(),
            "tpqi_snapshot": self.tpqi_snapshot,
            "plain_text": self.plain_text,
            "note": ("Confidence numbers are ORDINAL RANKING AID, not "
                      "calibrated probabilities. Every rule cites its source "
                      "inline in app/diagnostics.py or is marked UNSOURCED. "
                      "See DEVIATIONS_LOG D-37."),
        }


# ─────────────────────────────────────────────────────────────────────────────
# Primitive extraction
# ─────────────────────────────────────────────────────────────────────────────
def build_primitives(ctx, mf, nameplate) -> DiagnosticPrimitives:
    """Extract diagnostic primitives from the ctx + motor folder + nameplate.
    Missing sub-results leave the corresponding primitives as None."""
    p = DiagnosticPrimitives()
    prov = p.provenance

    # ── TPQI inputs (R_ratio, I_ratio) ──
    if ctx.tpqi is not None:
        inp = ctx.tpqi.inputs
        r = inp.get("R_ratio")
        if r is not None:
            p.r_ratio = float(r)
            p.r_ratio_dev_pct = round(abs(p.r_ratio - 1.0) * 100.0, 2)
            prov["r_ratio"] = "ctx.tpqi.inputs.R_ratio"
        i_ratio = inp.get("I_ratio")
        if i_ratio is not None:
            p.i_nl_over_i_fl = float(i_ratio)
            prov["i_nl_over_i_fl"] = "ctx.tpqi.inputs.I_ratio"
        # D-87: accept both new PF_steady_state and legacy PF_coldstart JSON key.
        pf = inp.get("PF_steady_state", inp.get("PF_coldstart"))
        if pf is not None:
            p.pf_steady_state = float(pf)
            src = "PF_steady_state" if "PF_steady_state" in inp else "PF_coldstart"
            prov["pf_steady_state"] = f"ctx.tpqi.inputs.{src}"

    # Direct ctx fallbacks (if TPQI didn't compute)
    if p.pf_steady_state is None and getattr(ctx, "pf_steady_state", None) is not None:
        p.pf_steady_state = float(ctx.pf_steady_state)
        prov["pf_steady_state"] = "ctx.pf_steady_state"
    if getattr(ctx, "rpm_noload", None) is not None:
        p.rpm_noload = float(ctx.rpm_noload)
        prov["rpm_noload"] = "ctx.rpm_noload"

    # ── Heating: per-zone rise + per-zone localisation + max slope ──
    # D-39: primary source is heating_operational.json (motor under load,
    # heat signal fully developed). Fall back to heating_noload.json if
    # operational not present, and set is_noload_only=True so downstream
    # thresholds are interpreted with no-load context (motor runs cooler
    # electrically but hotter than expected without pump load = broken fan
    # would still show at T_fan).
    heat_op = mf.base / "heating_operational.json"
    heat_nl = mf.base / "heating_noload.json"
    heat_path = None
    if heat_op.exists():
        heat_path = heat_op
        p.is_noload_only = False
        prov_source = "heating_operational.json"
    elif heat_nl.exists():
        heat_path = heat_nl
        p.is_noload_only = True
        prov_source = "heating_noload.json"
    if heat_path is not None:
        try:
            hd = json.loads(heat_path.read_text(encoding="utf-8"))
            dT1 = float(hd.get("dT_t_fan_c", 0.0))
            dT2 = float(hd.get("dT_t_shaft_c", 0.0))
            dT3 = float(hd.get("dT_t_cable_c", 0.0))
            p.dT_t_fan_c = round(dT1, 2)
            p.dT_t_shaft_c = round(dT2, 2)
            p.dT_t_cable_c = round(dT3, 2)
            p.t_fan_localisation_c = round(dT1 - (dT2 + dT3) / 2.0, 2)
            p.t_shaft_localisation_c = round(dT2 - (dT1 + dT3) / 2.0, 2)
            p.t_cable_localisation_c = round(dT3 - (dT1 + dT2) / 2.0, 2)
            prov["dT_t_fan_c"] = f"{prov_source}.dT_t_fan_c (fan zone)"
            prov["dT_t_shaft_c"] = f"{prov_source}.dT_t_shaft_c (shaft/bearing zone)"
            prov["dT_t_cable_c"] = f"{prov_source}.dT_t_cable_c (junction zone)"
            prov["t_fan_localisation_c"] = "dT_t1 − mean(dT_t2, dT_t3)"
            prov["t_shaft_localisation_c"] = "dT_t2 − mean(dT_t1, dT_t3)"
            prov["t_cable_localisation_c"] = "dT_t3 − mean(dT_t1, dT_t2)"
            prov["is_noload_only"] = (
                f"{'no heating_operational.json — using ' if p.is_noload_only else ''}"
                f"{prov_source}")
            s1 = float(hd.get("slope_t_fan_c_per_min", 0.0))
            s2 = float(hd.get("slope_t_shaft_c_per_min", 0.0))
            s3 = float(hd.get("slope_t_cable_c_per_min", 0.0))
            p.heating_slope_max_c_per_min = round(max(s1, s2, s3), 3)
            prov["heating_slope_max_c_per_min"] = (
                f"{prov_source} (max slope over T_fan/T_shaft/T_cable)")
        except Exception as e:
            _log.warning(f"heating file read failed ({heat_path.name}): {e}")

    # ── Installation Sub-D ratios ──
    if getattr(ctx, "installation_result", None) is not None:
        inst = ctx.installation_result
        # D-176: a ratio may be None (vibration not measured — MPU failed)
        p.vib_ratio = float(getattr(inst, "vib_ratio", None) or 0.0) or None
        p.sound_ratio = float(getattr(inst, "sound_ratio", None) or 0.0) or None
        prov["vib_ratio"] = "ctx.installation_result.vib_ratio"
        prov["sound_ratio"] = "ctx.installation_result.sound_ratio"

    # ── Cycling drift ──
    if getattr(ctx, "cycling_result", None) is not None:
        cy = ctx.cycling_result
        # D-143: a drift that was not computable stays None (R8), not 0 %.
        _mx, _ir = getattr(cy, "max_drift_pct", None), getattr(cy, "inrush_drift_pct", None)
        p.cycling_drift_max_pct = None if _mx is None else float(_mx)
        p.cycling_inrush_drift_pct = None if _ir is None else float(_ir)
        prov["cycling_drift_max_pct"] = "ctx.cycling_result.max_drift_pct"
        prov["cycling_inrush_drift_pct"] = "ctx.cycling_result.inrush_drift_pct"

    # ── PI band ──
    if getattr(ctx, "pi_result", None) is not None:
        p.pi_band = getattr(ctx.pi_result, "band", None)
        prov["pi_band"] = "ctx.pi_result.band"

    # Topology from the operator's inspection (D-186 switch, D-195 cap role).
    try:
        import json as _json
        topo = (_json.loads((mf.base / "inspection.json").read_text())
                .get("answers", {}).get("topology"))
    except (OSError, ValueError, AttributeError):
        topo = None

    # ── Capacitor delta from nameplate ──
    # D-195: the one capacitor field is the START cap on a cap-start motor
    # (legacy key name run_cap_*), the run cap on PSC / cap-start-cap-run.
    try:
        nom = float(getattr(nameplate, "run_cap_uf", None) or 0.0)
        meas = float(getattr(nameplate, "run_cap_uf_measured", None) or 0.0)
        if nom > 0 and meas > 0:
            p.cap_delta_run_pct = round(100.0 * (meas - nom) / nom, 2)
            role = {"cap_start": "START", "PSC": "RUN", "cap_start_cap_run": "RUN"}.get(
                topo, "UNSPECIFIED (topology not recorded)")
            prov["cap_delta_run_pct"] = (f"nameplate.run_cap_uf(_measured) — the {role} "
                                         f"capacitor (inspection topology = {topo!r})")
    except (TypeError, ValueError):
        pass

    # ── Operator observations ──
    p.hand_spin = getattr(ctx, "hand_spin", None) or "not_checked"
    p.bearing_sound = getattr(ctx, "bearing_sound", None) or "not_checked"
    prov["hand_spin"] = "ctx.hand_spin (operator input, D-37)"
    prov["bearing_sound"] = "ctx.bearing_sound (operator input, D-37)"
    p.switch_caps_freshly_serviced = (
        getattr(ctx, "switch_caps_freshly_serviced", None) or "not_checked")
    prov["switch_caps_freshly_serviced"] = (
        "ctx.switch_caps_freshly_serviced (operator input, D-38)")
    p.radial_play = getattr(ctx, "radial_play", None) or "not_checked"
    p.axial_play = getattr(ctx, "axial_play", None) or "not_checked"
    prov["radial_play"] = "ctx.radial_play (operator input, D-39)"
    prov["axial_play"] = "ctx.axial_play (operator input, D-39)"
    # ── has_pump (motor build config) ──
    # D-39: motors delivered without a pump are typically PSC / cap-run only
    # (no centrifugal switch). This shop confirmed the correlation.
    p.has_pump = bool(getattr(ctx, "has_pump", False))
    prov["has_pump"] = "ctx.has_pump (motor-id screen operator input)"
    # D-186: centrifugal switch from the operator's topology answer.
    p.has_centrifugal_switch = {"cap_start": True, "cap_start_cap_run": True,
                                "split_phase": True, "PSC": False}.get(topo)
    prov["has_centrifugal_switch"] = f"inspection.json topology = {topo!r}"

    # ── Mean V from raw_operational.csv (voltage-supply primitive) ──
    op_csv = mf.base / "raw_operational.csv"
    if op_csv.exists():
        try:
            vs = []
            with op_csv.open() as f:
                rdr = csv.reader(f); next(rdr, None)
                for row in rdr:
                    try:
                        v = float(row[1])
                        if v > 50.0:
                            vs.append(v)
                    except (IndexError, ValueError):
                        continue
            if vs:
                p.v_mains_mean = round(sum(vs) / len(vs), 2)
                prov["v_mains_mean"] = "raw_operational.csv (mean V, V>50 samples)"
        except Exception as e:
            _log.warning(f"raw_operational.csv V read failed: {e}")

    return p


# ─────────────────────────────────────────────────────────────────────────────
# Healthy bands (per primitive) — used by _matches for direction checks
# ─────────────────────────────────────────────────────────────────────────────
# I_ratio: 0.20–0.50 published band (D-34, TutorialsPoint / CircuitGlobe /
#          Electrical4U / EEES.in — "no-load current 20–30 % of rated,
#          extending to ~50 % for smaller motors").
_I_RATIO_UP_THRESH = 0.55           # above this = UP (elevated)
# PF_coldstart: 0.12–0.32 published no-load PF (D-34, worked example 0.217).
_PF_LOW_THRESH = 0.12               # below this = DOWN
_PF_HIGH_THRESH = 0.32              # above this = UP (unusual for uncoupled)
# Heating: config OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN (used by _band_up).
# Per-zone localisation: a zone is "localised hot" if it's running > 6 °C
# hotter than the mean of the other two zones (D-39 empirical, based on
# motor 24072026#1 where T_cable was +14 °C over the T_fan/T_shaft mean).
_ZONE_LOCAL_THRESH_C = 6.0
# Absolute rise thresholds for per-zone dT (rise above ambient). Values below
# the fault-detection band; motors operate fine at 40–50 °C rise. Beyond these
# we start ATTRIBUTING blame to a specific zone. D-39 empirical.
_DT_ZONE_HOT_THRESH_C = 25.0
# No-load context: no-load runs already exceed the operational cap on slope
# because there's no pump load pulling heat out. Multiply the slope UP band by
# this factor when p.is_noload_only == True. D-39 operator observation.
_NOLOAD_SLOPE_TOLERANCE_MULT = 1.5
# R_ratio deviation: >15 % triggers UP band (matches TPQI_TARGETS R_ratio_tol).
_R_RATIO_DEV_UP_PCT = 15.0
# Capacitor: ±10 % of nameplate (industry standard tolerance).
_CAP_DELTA_ABS_PCT = 10.0
# Vibration ratio: INSTALLATION_STABLE_RATIO_MAX (1.3) — above = elevated.
# Sound ratio: same bound.
# Cycling drift: CYCLING_DRIFT_CONSISTENT_MAX_PCT (5.0) — above = elevated.
# Mains V: IEC 60038 nominal 230 V ± 10 %.
_V_MAINS_NOMINAL = 230.0
_V_MAINS_TOL_PCT = 10.0


def _band_up(primitive_name: str, value: Optional[float]) -> bool:
    """Return True if `value` is ABOVE the healthy upper edge for this primitive."""
    if value is None:
        return False
    if primitive_name == "r_ratio_dev_pct":
        return value > _R_RATIO_DEV_UP_PCT
    if primitive_name == "i_nl_over_i_fl":
        return value > _I_RATIO_UP_THRESH
    if primitive_name == "pf_steady_state":
        return value > _PF_HIGH_THRESH
    if primitive_name in ("t_fan_localisation_c", "t_shaft_localisation_c",
                            "t_cable_localisation_c"):
        return value > _ZONE_LOCAL_THRESH_C
    if primitive_name in ("dT_t_fan_c", "dT_t_shaft_c", "dT_t_cable_c"):
        return value > _DT_ZONE_HOT_THRESH_C
    if primitive_name == "heating_slope_max_c_per_min":
        return value > OPRUN_INITIAL_SLOPE_MAX_C_PER_MIN
    if primitive_name == "vib_ratio":
        return value > INSTALLATION_STABLE_RATIO_MAX
    if primitive_name == "sound_ratio":
        return value > INSTALLATION_STABLE_RATIO_MAX
    if primitive_name == "cycling_drift_max_pct":
        return value > CYCLING_DRIFT_CONSISTENT_MAX_PCT
    if primitive_name == "cycling_inrush_drift_pct":
        return value > CYCLING_DRIFT_CONSISTENT_MAX_PCT
    if primitive_name == "cap_delta_run_pct":
        return abs(value) > _CAP_DELTA_ABS_PCT
    if primitive_name == "v_mains_mean":
        return value > _V_MAINS_NOMINAL * (1 + _V_MAINS_TOL_PCT / 100.0)
    return False


def _band_down(primitive_name: str, value: Optional[float]) -> bool:
    if value is None:
        return False
    if primitive_name == "pf_steady_state":
        return value < _PF_LOW_THRESH
    if primitive_name == "i_nl_over_i_fl":
        return value < 0.20
    if primitive_name == "rpm_noload":
        return value < 500
    if primitive_name == "v_mains_mean":
        return value < _V_MAINS_NOMINAL * (1 - _V_MAINS_TOL_PCT / 100.0)
    return False


# ─────────────────────────────────────────────────────────────────────────────
# Fault signature library (D-37 v1)
# ─────────────────────────────────────────────────────────────────────────────
_ISO_10816 = ("ISO 10816-1:1995 §5 vibration bands for Class I small "
               "machines; elevated ratio when moved from rigid to compliant "
               "mount = bearing wear / imbalance signature.")
_EASA_BRG  = ("EASA 'Bearing Failure Analysis' technical reference — "
               "worn bearings produce elevated vibration and audible "
               "rumble/grind; hand-spin roughness is a direct operator check.")
_FITZ_TURN = ("Fitzgerald, Electric Machinery 7th ed ch 6 — inter-turn "
               "shorts reduce effective winding impedance → elevated "
               "magnetising current at no-load; localised I²R heating at "
               "the coil-end near the shorted turns.")
_IEEE_43   = ("IEEE Std 43-2013 §7 — insulation-resistance testing; "
               "R@1min → grounded winding classification (FAILED band).")
_IEC_60034 = ("IEC 60034-1 §8 — thermal limits by insulation class. "
               "Sustained overload accelerates temperature rise beyond design.")
_IEC_60038 = ("IEC 60038 §5 — standard supply voltage 230 V ± 10 %.")
_VEINOTT_CS = ("Veinott, Fractional & Subfractional HP Motors ch 12 — "
                "centrifugal switch: if stuck closed, start capacitor "
                "remains connected → very high no-load current.")
_VEINOTT_CAP = ("Veinott ch 11 — run capacitor µF drift ±10 % is normal; "
                 "beyond that degrades PF and starting behaviour.")
# D-40: the loose_terminal fault (previously _LOOSE_TERMINAL) and every T_cable-based symptom / exclusion rule
# have been retired. T_cable sits over the winding-cable exit path and is the
# natural hot spot on every motor — treating T_cable elevation as a diagnostic
# anomaly produced systematic false positives. The loose_terminal fault
# itself was removed (no engineer runs a test with loose terminals in this
# shop — same discipline as D-36 wire-gauge and D-39 locked-rotor).
_HEURISTIC_FAN =("# WORKSHOP-HEURISTIC — T_fan sits on the fan-end housing "
                   "(config.TC_LOCATIONS). If the fan is broken or the cooling "
                   "path is blocked, the fan-end housing runs hot rather than "
                   "cool. D-39 operator disclosure: T_fan is the primary "
                   "cooling-deficiency signal in this rig.")
_D39_BEARING_T2 = ("D-39 operator disclosure — T_shaft sits on the shaft-end housing "
                    "(config.TC_LOCATIONS), the bearing conducts heat directly "
                    "into that housing when its races are pitted / dry / "
                    "misaligned. T_shaft elevation is the primary bearing thermal "
                    "signal in this rig.")
_D39_HAS_PUMP = ("D-39 operator disclosure — this workshop's motors that are "
                  "delivered WITHOUT a pump are typically PSC (permanent-split-"
                  "capacitor) or cap-run designs with no centrifugal switch. "
                  "has_pump == False therefore vetoes stuck-switch hypotheses.")
_D39_PI_HEALTHY = ("D-39 operator disclosure — extends D-38: any megger "
                    "reading that puts the insulation in a healthy band "
                    "(HEALTHY / GOOD / EXCELLENT / OVER_RANGE) is treated as "
                    "sufficient to rule out inter-turn shorts in this shop's "
                    "motor population. Physics-strict this is not universally "
                    "true (localised shorts can co-exist with intact ground "
                    "insulation) but the workshop's experience with this "
                    "specific customer base makes it a defensible operating "
                    "rule.")
_D39_PLAY = ("D-39 operator hand-check — with the motor off, the operator "
              "attempts to wobble the rotor radially (up/down inside the bore) "
              "and slide it axially. Radial play indicates a worn bearing race "
              "or air-gap eccentricity; axial play beyond the normal float "
              "indicates thrust-surface wear. Direct physical measurement, "
              "not derived.")
_ISO_21940 = ("ISO 21940-11 §5 — rotor balance quality grades. Imbalance "
               "primarily elevates vibration; sound elevated at rotating "
               "frequency.")
_MCSA_BAR  = ("Bonnett & Soukup, IEEE Trans IA vol-28 1992 (motor-current "
               "signature analysis) — broken rotor bars appear as slip-"
               "frequency sidebands and cycle-to-cycle starting variance.")


_FAULT_LIBRARY = (
    FaultSignature(
        fault_id="worn_bearings",
        display_name="Worn bearings (DE or NDE)",
        subsystem="mechanical",
        symptoms=(
            SymptomRule("vib_ratio", Direction.UP, 3,
                          "Sub-D vibration ratio elevated (unanchored/anchored)",
                          _ISO_10816),
            SymptomRule("sound_ratio", Direction.UP, 3,
                          "Sub-D sound ratio elevated (unanchored/anchored)",
                          _ISO_10816),
            # D-39: T_shaft = shaft-end housing = bearing zone. Elevation there is
            # the primary thermal signal for bearing wear.
            SymptomRule("t_shaft_localisation_c", Direction.UP, 3,
                          "T_shaft (shaft/bearing zone) running hotter than the "
                          "other two zones — heat conducting from the bearing "
                          "into the housing",
                          _D39_BEARING_T2),
            SymptomRule("dT_t_shaft_c", Direction.UP, 2,
                          "T_shaft absolute rise elevated above 25 °C",
                          _D39_BEARING_T2),
            SymptomRule("cycling_drift_max_pct", Direction.UP, 2,
                          "Cycling drift elevated (bearing state changes with heat)",
                          _EASA_BRG),
            SymptomRule("hand_spin", Direction.EQ, 3,
                          "Operator hand-spin: grinding",
                          _EASA_BRG, equals="grinding"),
            SymptomRule("bearing_sound", Direction.EQ, 3,
                          "Operator bearing sound: rumble",
                          _EASA_BRG, equals="rumble"),
            SymptomRule("bearing_sound", Direction.EQ, 3,
                          "Operator bearing sound: grind",
                          _EASA_BRG, equals="grind"),
            # D-39: radial play is a direct hand-check for worn bearings.
            SymptomRule("radial_play", Direction.EQ, 3,
                          "Operator can wobble rotor radially — bearings have "
                          "lost their grip on the shaft",
                          _D39_PLAY, equals="yes"),
            SymptomRule("i_nl_over_i_fl", Direction.UP, 1,
                          "Slight I_NL elevation from mechanical drag",
                          _EASA_BRG),
        ),
        exclusions=(
            ExclusionRule("hand_spin",
                            "Operator explicitly reported hand_spin=smooth",
                            veto=False,
                            citation=_EASA_BRG,
                            equals="smooth"),
            ExclusionRule("bearing_sound",
                            "Operator explicitly reported bearing_sound=quiet",
                            veto=False,
                            citation=_EASA_BRG,
                            equals="quiet"),
            # D-39: operator explicitly checked for radial play and found none.
            ExclusionRule("radial_play",
                            "Operator checked rotor radially — no play. "
                            "Bearings are holding the shaft centred",
                            veto=False,
                            citation=_D39_PLAY,
                            equals="no"),
            # D-40: T_cable-based exclusion removed. T_cable hot is baseline for every
            # motor in this rig (T_cable sits over the winding cable exit path),
            # so subtracting confidence when T_cable is localised-hot would fire
            # on essentially every motor and unfairly penalise the bearing
            # hypothesis. T_fan exclusion retained — a genuinely hot fan-end
            # housing DOES indicate cooling issue rather than bearings.
            ExclusionRule("t_fan_localisation_c",
                            "Heat localises at T_fan (fan zone), not T_shaft (bearing "
                            "zone) — points at cooling rather than bearings",
                            veto=False,
                            citation=_D39_BEARING_T2,
                            threshold=_ZONE_LOCAL_THRESH_C,
                            direction=Direction.UP),
        ),
        coherence_min_symptoms=2,
        citation_summary=_ISO_10816 + " " + _EASA_BRG + " " + _D39_BEARING_T2,
    ),
    FaultSignature(
        fault_id="shorted_stator_turns_few",
        display_name="Shorted stator turns (few)",
        subsystem="electrical",
        symptoms=(
            # D-40: T_cable-based symptom rules removed. T_cable sits over the junction
            # box which is the ONLY exit path for winding cables — T_cable being
            # hotter than T_fan/T_shaft is baseline behavior for every motor in this
            # rig (config.TC_LOCATIONS documents this), NOT a diagnostic
            # signal for inter-turn shorts. Rely on I_NL elevation + megger
            # ground truth (PI band vetoes below).
            SymptomRule("i_nl_over_i_fl", Direction.UP, 3,
                          "I_NL/I_FL elevated (magnetising current increased)",
                          _FITZ_TURN),
            SymptomRule("heating_slope_max_c_per_min", Direction.UP, 2,
                          "Excess heating rate under load",
                          _FITZ_TURN),
            SymptomRule("pf_steady_state", Direction.DOWN, 1,
                          "PF drops below no-load band (shorted turns add loss)",
                          _FITZ_TURN),
        ),
        exclusions=(
            ExclusionRule("pi_band",
                            "PI band = FAILED (that's insulation breakdown, "
                            "different fault)",
                            veto=True,
                            citation=_IEEE_43,
                            equals="FAILED"),
            ExclusionRule("pi_band",
                            "Megger FAULT (D-177 intact check) — insulation "
                            "breakdown, different fault",
                            veto=True,
                            citation=_IEEE_43,
                            equals="FAULT"),
            ExclusionRule("pi_band",
                            "Megger INTACT (D-177: ≥ IEEE 43 minimum at 1 and "
                            "3 min) → shop disclosure vetoes shorted-turns "
                            "hypothesis",
                            veto=True,
                            citation=_D39_PI_HEALTHY,
                            equals="INTACT"),
            # D-38 / D-39: operator disclosure — any megger reading in a
            # healthy band vetoes turn-to-turn shorts in this shop's motor
            # population. See _D39_PI_HEALTHY for the physics caveat.
            ExclusionRule("pi_band",
                            "PI band = OVER_RANGE (megger pinned) → shop "
                            "disclosure vetoes shorted-turns hypothesis",
                            veto=True,
                            citation=_D39_PI_HEALTHY,
                            equals="OVER_RANGE"),
            ExclusionRule("pi_band",
                            "PI band = EXCELLENT (PI ≥ 4) → shop disclosure "
                            "vetoes shorted-turns hypothesis (IEEE 43-2013 "
                            "excellent band)",
                            veto=True,
                            citation=_D39_PI_HEALTHY,
                            equals="EXCELLENT"),
            ExclusionRule("pi_band",
                            "PI band = GOOD (2 ≤ PI < 4) → shop disclosure "
                            "vetoes shorted-turns hypothesis (IEEE 43-2013 "
                            "good band)",
                            veto=True,
                            citation=_D39_PI_HEALTHY,
                            equals="GOOD"),
            ExclusionRule("pi_band",
                            "PI band = HEALTHY / OK → shop disclosure vetoes "
                            "shorted-turns hypothesis",
                            veto=True,
                            citation=_D39_PI_HEALTHY,
                            equals="HEALTHY"),
        ),
        coherence_min_symptoms=2,
        citation_summary=_FITZ_TURN + " " + _D39_PI_HEALTHY,
    ),
    FaultSignature(
        fault_id="stuck_centrifugal_switch",
        display_name="Stuck centrifugal switch (start cap remains connected)",
        subsystem="electrical",
        symptoms=(
            # D-40: T_cable-based symptom removed. T_cable hot is baseline; not a
            # diagnostic signal for a stuck switch. Rely on the direct
            # electrical signature — the start capacitor stays connected,
            # dumping V·ωC reactive current on top of the magnetising current.
            SymptomRule("i_nl_over_i_fl", Direction.UP, 3,
                          "Very elevated I_NL: start-cap reactive current "
                          "adds ~ V·ωC on top of no-load magnetising",
                          _VEINOTT_CS),
            SymptomRule("heating_slope_max_c_per_min", Direction.UP, 2,
                          "Extra current → extra heating",
                          _VEINOTT_CS),
        ),
        exclusions=(
            # D-186: a PSC motor has no centrifugal switch — full veto from the
            # operator's TOPOLOGY answer. (Was D-39 has_pump == False; since
            # D-182 has_pump only means "tested uncoupled", and the 2026-10-24
            # cap-start motors were all wrongly vetoed.)
            ExclusionRule("has_centrifugal_switch",
                            "Topology has no centrifugal switch (PSC, operator inspection)",
                            veto=True,
                            citation="Inspection topology (D-90); Veinott ch 11 (PSC has no switch)",
                            equals=False),
            # D-38: operator explicitly reports switch was freshly serviced.
            ExclusionRule("switch_caps_freshly_serviced",
                            "Operator disclosed switch was freshly serviced "
                            "during rewind — new switch cannot be stuck",
                            veto=True,
                            citation="D-38 operator disclosure",
                            equals="yes"),
        ),
        coherence_min_symptoms=1,
        citation_summary=_VEINOTT_CS + " D-38 fresh-service veto. "
                            "D-186 PSC-topology veto.",
    ),
    FaultSignature(
        fault_id="run_capacitor_drift",
        display_name="Capacitor µF drift beyond ±10 % (start cap on cap-start, run cap on PSC)",
        subsystem="electrical",
        symptoms=(
            SymptomRule("cap_delta_run_pct", Direction.UP, 3,
                          "Measured µF differs from nameplate by > 10 %",
                          _VEINOTT_CAP),
            SymptomRule("pf_steady_state", Direction.DOWN, 1,
                          "PF suffers when run cap is off-spec",
                          _VEINOTT_CAP),
        ),
        exclusions=(
            # D-38: fresh capacitors → measured drift is manufacturer
            # tolerance, not degradation.
            ExclusionRule("switch_caps_freshly_serviced",
                            "Operator disclosed capacitors freshly replaced — "
                            "any µF delta is manufacturer tolerance, not drift",
                            veto=False,   # subtract, not full veto — new cap
                            citation="D-38 operator disclosure",  # can still be out-of-spec
                            equals="yes"),
        ),
        coherence_min_symptoms=1,
        citation_summary=_VEINOTT_CAP + " D-38: fresh-service exclusion.",
    ),
    # D-40: loose_terminal_junction_box REMOVED entirely. Same class as D-36
    # (wire-gauge blame forbidden) and D-39 (locked_rotor removed): no
    # engineer at this workshop runs a diagnostic test with a loose terminal
    # in the junction box — the operator disclosure is that terminal
    # tightness is verified before energising. Making "loose terminal" a
    # ranked hypothesis is offensive to competent shop practice and
    # produced systematic false positives because T_cable (the primitive that
    # was driving it) is ALWAYS the hottest zone by design (the junction
    # box is the sole exit path for winding heat; see config.TC_LOCATIONS).
    FaultSignature(
        fault_id="air_gap_eccentricity",
        display_name="Air-gap eccentricity (static or dynamic)",
        subsystem="mechanical",
        symptoms=(
            SymptomRule("vib_ratio", Direction.UP, 3,
                          "Vibration ratio elevated: eccentric rotor "
                          "pulls unevenly through each rotation",
                          _ISO_10816),
            SymptomRule("sound_ratio", Direction.UP, 3,
                          "Sound ratio elevated: rotor may lightly rub stator",
                          _ISO_10816),
            SymptomRule("i_nl_over_i_fl", Direction.UP, 2,
                          "Elevated magnetising current from uneven air gap",
                          _FITZ_TURN),
            SymptomRule("cycling_drift_max_pct", Direction.UP, 1,
                          "Small cycle-to-cycle variance from air-gap change",
                          _ISO_10816),
            # D-39: radial play is a direct physical check for eccentricity.
            SymptomRule("radial_play", Direction.EQ, 3,
                          "Operator can wobble rotor radially — rotor not "
                          "centred in the stator bore",
                          _D39_PLAY, equals="yes"),
        ),
        exclusions=(
            # D-39: operator explicitly reports no radial play → rotor is
            # centred; eccentricity is unlikely.
            ExclusionRule("radial_play",
                            "Operator confirmed no radial play — rotor is "
                            "centred in the bore",
                            veto=False,
                            citation=_D39_PLAY,
                            equals="no"),
        ),
        coherence_min_symptoms=2,
        citation_summary=_ISO_10816 + " " + _D39_PLAY,
    ),
    FaultSignature(
        fault_id="rotor_imbalance",
        display_name="Rotor imbalance",
        subsystem="mechanical",
        symptoms=(
            SymptomRule("vib_ratio", Direction.UP, 3,
                          "Vibration ratio elevated by rotating unbalance",
                          _ISO_21940),
            SymptomRule("sound_ratio", Direction.UP, 2,
                          "Elevated sound at running frequency",
                          _ISO_21940),
        ),
        exclusions=(
            ExclusionRule("hand_spin",
                            "Operator reports hand_spin=bent (that's a shaft "
                            "issue not pure imbalance)",
                            veto=False,
                            citation=_EASA_BRG,
                            equals="bent"),
        ),
        coherence_min_symptoms=1,
        citation_summary=_ISO_21940,
    ),
    FaultSignature(
        fault_id="broken_rotor_bar",
        display_name="Broken rotor bar (cage motor)",
        subsystem="electrical",
        symptoms=(
            SymptomRule("cycling_drift_max_pct", Direction.UP, 3,
                          "Cycle-to-cycle starting variance (MCSA sidebands)",
                          _MCSA_BAR),
            SymptomRule("cycling_inrush_drift_pct", Direction.UP, 2,
                          "Inrush current varies cycle-to-cycle",
                          _MCSA_BAR),
            SymptomRule("i_nl_over_i_fl", Direction.UP, 1,
                          "Slight no-load current elevation",
                          _MCSA_BAR),
        ),
        exclusions=(
            ExclusionRule("rpm_noload",
                            "RPM at rated speed rules out severe bar breakage",
                            veto=False,
                            citation=_MCSA_BAR,
                            threshold=2500.0,
                            direction=Direction.UP),
        ),
        coherence_min_symptoms=2,
        citation_summary=_MCSA_BAR,
    ),
    FaultSignature(
        fault_id="insulation_breakdown",
        display_name="Insulation breakdown (grounded winding)",
        subsystem="insulation",
        symptoms=(
            SymptomRule("pi_band", Direction.EQ, 3,
                          "PI band = FAILED: winding grounded, insulation "
                          "resistance ≤ 0 or below IEEE 43 minimum",
                          _IEEE_43, equals="FAILED"),
            SymptomRule("pi_band", Direction.EQ, 3,
                          "Megger FAULT (D-177): insulation below the IEEE 43 "
                          "minimum at 1 or 3 min",
                          _IEEE_43, equals="FAULT"),
        ),
        exclusions=(),
        coherence_min_symptoms=1,
        citation_summary=_IEEE_43,
    ),
    # D-39: locked_rotor_or_severe_stall REMOVED entirely. By the time the
    # diagnostic engine runs, the motor has completed cold-start → no-load →
    # operational, meaning it obviously rotates. The 60 s no-load safety cap
    # and 120 °C thermal cutoff in the firmware also prevent a genuine
    # locked-rotor condition from ever reaching this analysis stage. Keeping
    # the rule was only producing false positives when rpm_noload happened
    # to be missing from ctx (D-38 audit). Removed per operator disclosure.
    FaultSignature(
        fault_id="voltage_supply_anomaly",
        display_name="Voltage supply anomaly (out of 230 V ±10 %)",
        subsystem="supply",
        symptoms=(
            SymptomRule("v_mains_mean", Direction.UP, 3,
                          "Mean mains V above IEC 60038 tolerance (>253 V)",
                          _IEC_60038),
            SymptomRule("v_mains_mean", Direction.DOWN, 3,
                          "Mean mains V below IEC 60038 tolerance (<207 V)",
                          _IEC_60038),
        ),
        exclusions=(),
        coherence_min_symptoms=1,
        citation_summary=_IEC_60038,
    ),
    FaultSignature(
        fault_id="fan_or_cooling_deficient",
        display_name="Cooling deficient (fan blade / air path)",
        subsystem="thermal",
        symptoms=(
            # D-39: T_fan = fan-end housing. If cooling is deficient it runs
            # hotter than the other two zones (rather than staying cool as
            # a functioning fan-end normally does).
            SymptomRule("t_fan_localisation_c", Direction.UP, 3,
                          "T_fan (fan zone) running > 6 °C hotter than the other "
                          "two zones — fan not moving air / air path blocked",
                          _HEURISTIC_FAN),
            SymptomRule("dT_t_fan_c", Direction.UP, 2,
                          "T_fan absolute rise elevated above 25 °C",
                          _HEURISTIC_FAN),
            SymptomRule("heating_slope_max_c_per_min", Direction.UP, 2,
                          "Excess heating rate with normal electrical primitives",
                          _HEURISTIC_FAN),
            SymptomRule("vib_ratio", Direction.UP, 1,
                          "Broken fan blade may add mechanical imbalance",
                          _HEURISTIC_FAN),
        ),
        exclusions=(
            ExclusionRule("i_nl_over_i_fl",
                            "I_NL elevated → electrical fault more likely",
                            veto=False,
                            citation=_HEURISTIC_FAN,
                            threshold=_I_RATIO_UP_THRESH,
                            direction=Direction.UP),
            # D-40: T_cable exclusion removed — T_cable hot is baseline, would fire on
            # every motor. T_shaft exclusion retained — a genuinely hot bearing
            # zone DOES indicate bearings rather than cooling.
            ExclusionRule("t_shaft_localisation_c",
                            "Heat is at T_shaft (bearing), not T_fan (fan zone)",
                            veto=False,
                            citation=_HEURISTIC_FAN,
                            threshold=_ZONE_LOCAL_THRESH_C,
                            direction=Direction.UP),
            # D-39: no-load-only context — elevated slope alone doesn't imply
            # broken cooling because no-load motors just run hotter without
            # load-driven flow through the pump.
            ExclusionRule("is_noload_only",
                            "Only no-load heating data available — elevated "
                            "slope may be no-load thermal behaviour, not fan "
                            "failure. Confirm with operational run.",
                            veto=False,
                            citation="D-39 operator disclosure — motors run "
                                        "differently under no-load",
                            equals=True),
        ),
        coherence_min_symptoms=2,
        citation_summary=_HEURISTIC_FAN,
    ),
)


# ─────────────────────────────────────────────────────────────────────────────
# Match + score
# ─────────────────────────────────────────────────────────────────────────────
def _matches(rule: SymptomRule, prim: DiagnosticPrimitives) -> tuple[bool, str]:
    """Return (matched, human_string_with_actual_value)."""
    val = getattr(prim, rule.primitive, None)
    if val is None:
        return False, ""
    if rule.direction == Direction.EQ:
        if str(val) == rule.equals:
            return True, f"{rule.primitive} = {val} ({rule.reason})"
        return False, ""
    if rule.direction == Direction.UP:
        if rule.threshold is not None:
            hit = float(val) > rule.threshold
        else:
            hit = _band_up(rule.primitive, float(val))
        if hit:
            return True, f"{rule.primitive}={val} ↑ ({rule.reason})"
        return False, ""
    if rule.direction == Direction.DOWN:
        if rule.threshold is not None:
            hit = float(val) < rule.threshold
        else:
            hit = _band_down(rule.primitive, float(val))
        if hit:
            return True, f"{rule.primitive}={val} ↓ ({rule.reason})"
    return False, ""


def _excludes(rule: ExclusionRule, prim: DiagnosticPrimitives) -> tuple[bool, str]:
    val = getattr(prim, rule.primitive, None)
    if val is None:
        return False, ""
    if rule.equals is not None:
        # Direct == handles str, bool, int (has_pump is a bool per D-39).
        if val == rule.equals:
            return True, rule.condition
        return False, ""
    if rule.threshold is not None:
        if rule.direction == Direction.UP:
            if float(val) > rule.threshold:
                return True, rule.condition
        elif rule.direction == Direction.DOWN:
            if float(val) < rule.threshold:
                return True, rule.condition
        else:
            # No direction given → treat threshold as an UP band by default
            # (matches existing behavior for _band_up primitives).
            if _band_up(rule.primitive, float(val)):
                return True, rule.condition
    return False, ""


def score_hypothesis(sig: FaultSignature,
                       prim: DiagnosticPrimitives) -> Hypothesis:
    """Confidence = sum(matched_weight) × 15, capped at 100.
    Rationale for the ×15 factor:
      • 1 WEAK (w=1) hit alone   → 15  → below MIN_TO_REPORT (25), drops
      • 1 MODERATE (w=2) hit     → 30  → shows on the list but low band
      • 1 STRONG (w=3) hit       → 45  → moderate band
      • 2 STRONG hits            → 90  → high band, needs coherence too
      • 3+ STRONG hits           → 100 (capped)
    So no fault reaches "confident" (>=60) on a single signal — the
    coherence gate is enforced structurally by the point curve, not
    just the min-symptoms count. Absolute-weight (not ratio-of-max)
    means faults with many optional weak signals aren't punished for
    only hitting the strong ones."""
    matched: list = []
    matched_weight = 0
    seen_primitives: set = set()
    for s in sig.symptoms:
        hit, human = _matches(s, prim)
        if hit and (s.primitive, s.direction, s.equals) not in seen_primitives:
            matched.append(human)
            matched_weight += s.weight
            seen_primitives.add((s.primitive, s.direction, s.equals))
    confidence = min(100.0, matched_weight * 15.0)

    # Operator-observation bonus: hand_spin or bearing_sound direct
    # observation is a very high-specificity signal — add +10 if any
    # operator observation participated in the match (once per hypothesis).
    if any(p in ("hand_spin", "bearing_sound")
             for p, _d, _e in seen_primitives):
        confidence = min(100.0, confidence + 10.0)

    # Coherence gate: need coherence_min_symptoms matched to break out
    # of the WEAK band (< 40). Prevents single-signal noise dominating.
    if len(matched) < sig.coherence_min_symptoms:
        confidence = min(confidence, 40.0)

    # Exclusions
    excl_applied: list = []
    for ex in sig.exclusions:
        excludes, condition = _excludes(ex, prim)
        if excludes:
            excl_applied.append(condition)
            if ex.veto:
                confidence = 0.0
            else:
                confidence = max(0.0, confidence - 20.0)

    citations = [s.citation for s in sig.symptoms
                    if (s.primitive, s.direction, s.equals) in seen_primitives]
    citations = list(dict.fromkeys(citations))   # dedupe preserving order

    reasoning = (
        f"{sig.display_name} — {confidence:.0f}%. "
        f"Matched: {'; '.join(matched) if matched else 'no strong symptoms hit'}. "
        f"{'Exclusions applied: ' + '; '.join(excl_applied) + '. ' if excl_applied else ''}"
        "NOTE: confidence is ORDINAL RANKING AID, not a calibrated probability."
    )

    return Hypothesis(
        fault_id=sig.fault_id,
        display_name=sig.display_name,
        subsystem=sig.subsystem,
        confidence=round(confidence, 1),
        matched_symptoms=matched,
        exclusions_applied=excl_applied,
        plain_reasoning=reasoning,
        citations=citations,
    )


# PART L (D-97): populated-critical-primitive-fraction false-negative guard.
# The seven critical primitives that a bare-minimum diagnostic pass needs.
# `hand_spin != "not_checked"` counts as "populated" for the operator-input
# slot — an explicit "unknown" is populated (it was answered), only
# "not_checked" (no answer collected) counts as absent.
_CRITICAL_PRIMITIVES = (
    "r_ratio", "i_nl_over_i_fl", "pf_steady_state",
    "pi_band", "dT_t_shaft_c", "vib_broadband_rms_g",
    "hand_spin",
)
# Below this many populated critical primitives, refuse to emit "no fault
# detected" and return an INSUFFICIENT_DATA finding instead. Threshold is
# < half of the critical set — any lower and the negative verdict is
# not defensible.
MIN_POPULATED_CRITICALS_FOR_NEGATIVE = 4


def populated_critical_primitive_count(prim: DiagnosticPrimitives) -> tuple[int, list[str]]:
    """Count how many of the seven critical primitives are populated on
    `prim`. Returns (n_populated, missing_field_names). 'Populated' means
    the field is not None; for `hand_spin` it also must not be
    "not_checked" (i.e. the operator actually answered)."""
    populated: list[str] = []
    missing: list[str] = []
    for name in _CRITICAL_PRIMITIVES:
        val = getattr(prim, name, None)
        if val is None or val == "not_checked":
            missing.append(name)
        else:
            populated.append(name)
    return len(populated), missing


def _insufficient_data_finding(n_populated: int, missing: list[str]) -> str:
    return (
        f"INSUFFICIENT_DATA — only {n_populated} of "
        f"{len(_CRITICAL_PRIMITIVES)} critical primitives populated "
        f"(need ≥ {MIN_POPULATED_CRITICALS_FOR_NEGATIVE}). "
        f"Missing: {', '.join(missing)}. "
        "This is NOT a 'no fault detected' verdict — the diagnostic "
        "engine cannot rule out a fault when critical inputs are absent."
    )


def compute_diagnostics_from_primitives(prim: DiagnosticPrimitives) -> DiagnosticsResult:
    """Run the fault-scoring engine on a pre-built DiagnosticPrimitives.

    Useful for testing and the Bayesian comparison panel (D-74/D-76) where
    the caller already has the primitives and doesn't need the full rig context.
    """
    all_hyps = [score_hypothesis(sig, prim) for sig in _FAULT_LIBRARY]
    ranked = [h for h in all_hyps
                if h.confidence >= DIAGNOSTICS_CONFIDENCE_MIN_TO_REPORT]
    ranked.sort(key=lambda h: (-h.confidence, h.fault_id))
    lines = [f"{h.fault_id} – {h.confidence:.0f}% – {h.plain_reasoning}"
             for h in ranked]
    if lines:
        plain_text = ("Ranked diagnostic hypotheses (ordinal only):\n\n"
                       + "\n".join(lines))
    else:
        # PART L guard — before emitting "no hypothesis reached threshold",
        # verify enough critical primitives are populated to make that a
        # defensible verdict.
        n_pop, missing = populated_critical_primitive_count(prim)
        if n_pop < MIN_POPULATED_CRITICALS_FOR_NEGATIVE:
            plain_text = _insufficient_data_finding(n_pop, missing)
        else:
            out = _out_of_band(prim)
            if out:
                # D-187 (R8): an out-of-band signal with no matching rule is
                # "not diagnosed", never "healthy".
                plain_text = (
                    f"No fault rule reached {DIAGNOSTICS_CONFIDENCE_MIN_TO_REPORT:.0f}%, but these "
                    f"signals are OUTSIDE their healthy band: {'; '.join(out)}. NOT diagnosed — "
                    "the engine has no rule that explains them; treat as an unexplained "
                    "abnormality and check the TPQI advisories.")
            else:
                plain_text = (
                    f"No hypothesis reached {DIAGNOSTICS_CONFIDENCE_MIN_TO_REPORT:.0f}%. "
                    f"{n_pop} of {len(_CRITICAL_PRIMITIVES)} critical primitives populated and "
                    "every banded signal is within its healthy band.")
    return DiagnosticsResult(ranked=ranked, primitives=prim, plain_text=plain_text)


_BANDED = ("r_ratio_dev_pct", "i_nl_over_i_fl", "pf_steady_state", "t_fan_localisation_c",
           "t_shaft_localisation_c", "t_cable_localisation_c", "dT_t_fan_c", "dT_t_shaft_c",
           "dT_t_cable_c", "heating_slope_max_c_per_min", "vib_ratio", "sound_ratio",
           "cycling_drift_max_pct", "cycling_inrush_drift_pct", "cap_delta_run_pct", "v_mains_mean")


def _out_of_band(prim: DiagnosticPrimitives) -> list[str]:
    """D-187: every banded primitive outside its healthy band (the same
    _band_up / _band_down edges the rules use)."""
    out = []
    for name in _BANDED:
        v = getattr(prim, name, None)
        if _band_up(name, v):
            out.append(f"{name}={v} above band")
        elif _band_down(name, v):
            out.append(f"{name}={v} below band")
    return out


def compute_diagnostics(ctx, mf, nameplate) -> DiagnosticsResult:
    prim = build_primitives(ctx, mf, nameplate)
    # D-187 (R6): ranking and the plain-text verdict have ONE owner.
    base = compute_diagnostics_from_primitives(prim)
    ranked, plain_text = base.ranked, base.plain_text

    tpqi_snap = None
    if ctx.tpqi is not None:
        try:
            tpqi_snap = ctx.tpqi.as_dict()
        except Exception:
            tpqi_snap = None

    return DiagnosticsResult(
        ranked=ranked,
        primitives=prim,
        tpqi_snapshot=tpqi_snap,
        plain_text=plain_text,
    )
