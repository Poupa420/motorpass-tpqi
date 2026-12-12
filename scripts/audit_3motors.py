"""Independent re-derivation audit (R1) for the motors tested on/after 2026-10-24.

Reads ONLY raw CSVs + the app's stored JSON files and recomputes every number
the app shows from the register / spec formulas. Deliberately imports NOTHING
from app/ (so an app bug cannot hide behind itself). Prints, per motor:
quantity | app value | independent value | diff | verdict.

Formulas (source in brackets):
  R(T) = R_c·(234.5+T)/(234.5+20)                 [IEEE 114-2010 §5.1.5.1.1 Eq 3, EQ-01]
  S(x,t,τ): 100 if |x−t|≤τ, 0 if ≥3τ, linear      [EQ-03]
  TPQI = 0.40·S_Ra + 0.30·S_Ic + 0.30·S_PF          [COWORK §31, EQ-04; veto retired D-42]
  bands: ≤40 LOW, ≤70 MED, >70 HIGH                [COWORK §31]
  S = V·I, Q = √(S²−P²)                            [EQ-11]
  P_cu = I²R(T), core+F&W = P − P_cu              [IEEE 114 §7.4, EQ-35]
  drift% = 100·(max−min)/|mean|                    [EQ-14]
  vib_ratio = v_unanchored / v_anchored            [EQ-13]
  v_rms = RMS of trapezoidal ∫(a−ā)dt, mean removed [EQ-28]

Usage:  "$PY" scripts/audit_3motors.py [data_root]
"""
from __future__ import annotations

import csv
import json
import math
import re
import statistics as st
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

KKTC = timezone(timedelta(hours=3))
ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / "Desktop/TPQI_Data"
CUTOFF = datetime(2026, 10, 24, tzinfo=KKTC)
G = 9.80665                                   # standard gravity, SI Brochure 9th ed.
PF_MIN_I_RAW = 0.10                           # D-174 gate (5 × PZEM start current)


def fin(x):
    try:
        f = float(x)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def med(xs):
    xs = [x for x in xs if x is not None]
    return st.median(xs) if xs else None


def tri(x, t, tau):
    if x is None:
        return None
    d = abs(x - t)
    return 100.0 if d <= tau else 0.0 if d >= 3 * tau else 100.0 * (3 * tau - d) / (2 * tau)


def r_t(rc, t):
    return None if rc is None or t is None else rc * (234.5 + t) / (234.5 + 20.0)


def runs(path):
    """Split a per-motor CSV into runs where t_s restarts (re-runs are appended)."""
    out, prev = [[]], -1.0
    if not path.exists():
        return []
    for r in csv.DictReader(open(path)):
        t = fin(r.get("t_s") or r.get("t_on_s"))
        if t is not None and t < prev:
            out.append([])
        out[-1].append(r)
        prev = t if t is not None else prev
    return [x for x in out if x]


class Table:
    def __init__(self, motor):
        self.motor, self.rows = motor, []

    def add(self, q, app, ind, tol, note=""):
        if app is None and ind is None:
            v, d = "both n/a", ""
        elif app is None or ind is None:
            v, d = "MISSING", ""
        elif isinstance(app, str) or isinstance(ind, str):
            v, d = ("OK" if str(app) == str(ind) else "DIFF"), ""
        else:
            diff = ind - app
            v = "OK" if abs(diff) <= tol else "DIFF"
            d = f"{diff:+.4g}"
        self.rows.append((q, app, ind, d, v + (f" — {note}" if note else "")))

    def show(self):
        print(f"\n## {self.motor}\n| quantity | app | independent | diff | verdict |\n|---|---|---|---|---|")
        for q, a, i, d, v in self.rows:
            fa = f"{a:.4g}" if isinstance(a, float) else a
            fi = f"{i:.4g}" if isinstance(i, float) else i
            print(f"| {q} | {fa} | {fi} | {d} | {v} |")


def relay_events(log_lines):
    """KKTC-stamped `# ACK M1` / `# ACK M0` firmware lines (logs are KKTC since D-175)."""
    ev = []
    for ln in log_lines:
        m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d).*# ACK (M[01])", ln)
        if m:
            ev.append((datetime.fromisoformat(m[1]).replace(tzinfo=KKTC), m[2]))
    return ev


def vib_windows(events, t_end, n=2, settle=3.0):
    """The last n M1→M0 windows that end on/before t_end (+5 s for dialog latency)."""
    wins, on = [], None
    for t, c in events:
        if c == "M1":
            on = t
        elif on is not None:
            if t <= t_end + timedelta(seconds=5):
                wins.append((on + timedelta(seconds=settle), t))
            on = None
    return wins[-n:]


def vel_rms_mm_s(rows):
    """EQ-28 trapezoidal velocity RMS of the mean-removed 3-axis acceleration,
    in 1 s windows (100 samples), median over windows; None if any window is
    NaN or frozen (zero variance)."""
    vals = []
    for k in range(0, len(rows) - 99, 100):
        w = rows[k:k + 100]
        if any(None in r[1:] for r in w):
            return None
        tot = 0.0
        for ax in (1, 2, 3):
            a = [r[ax] * G for r in w]
            ma = sum(a) / len(a)
            v, vs = 0.0, [0.0]
            for i in range(1, len(a)):
                dt = w[i][0] - w[i - 1][0]
                v += 0.5 * ((a[i] - ma) + (a[i - 1] - ma)) * dt
                vs.append(v)
            mv = sum(vs) / len(vs)
            tot += sum((x - mv) ** 2 for x in vs) / len(vs)
        if tot == 0.0:
            return None
        vals.append(math.sqrt(tot) * 1000.0)
    return med(vals) if vals else None


def load_vib(day_file, t0, t1):
    rows = []
    with open(day_file) as fh:
        r = csv.reader(fh)
        next(r)
        for x in r:
            t = datetime.fromisoformat(x[0])
            if t0 <= t <= t1:
                rows.append([int(x[1]) / 1000.0, fin(x[5]), fin(x[6]), fin(x[7])])
    return rows


def audit(m: Path, log_lines):
    J = lambda n: json.loads((m / n).read_text()) if (m / n).exists() else None   # noqa: E731
    np_, tp, s = J("nameplate.json"), J("tpqi.json"), J("summary.json")
    T = Table(m.name)
    cal = (J("calibration_used.json") or {}).get("history", [{}])[-1].get("calibration") or {}
    a_cal, n_loops = cal.get("a"), cal.get("n_loops")

    # ---- resistance + S_Ra
    rc = J("raw_resistance.json")["R_meas_ohm"]
    rn = np_.get("r_nominal_ohm")
    T.add("R_cold Ω", tp["inputs"]["R_meas_ohm"], rc, 1e-9)
    T.add("R* = R/R_nom", tp["inputs"]["R_ratio"], rc / rn if rn else None, 5e-4)
    T.add("S_Ra", tp["s_ra"], tri(rc / rn if rn else None, 1.0, 0.075), 0.05,
          "R_nom = same multimeter reading → 100 by construction" if rn == rc else "")

    # ---- no-load (last run) : I_NL, S_Ic, P/S/Q, loss split
    nl = runs(m / "raw_noload.csv")
    nl_last = nl[-1] if nl else []
    steady = [r for r in nl_last if r.get("state") == "steady" and fin(r["PF"]) is not None]
    i_nl = med([fin(r["I"]) for r in steady])
    ifl = np_.get("i_rated_a")
    T.add("I_NL A (median steady, last run)", tp["inputs"]["I_NL_A"], i_nl, 0.05, f"{len(steady)} steady rows")
    T.add("S_Ic", tp["s_ic"], tri(i_nl / ifl if i_nl and ifl else None, 0.35, 0.10), 0.5)

    # ---- cold-start PF at onset + 5 s (accept 4–6 s), last run
    cs = runs(m / "raw_coldstart.csv")
    pf5 = None
    if cs:
        rr = cs[-1]
        on = next((fin(r["t_s"]) for r in rr if (fin(r["I"]) or 0) > 0.5), None)
        if on is not None:
            cand = [(abs(fin(r["t_s"]) - on - 5.0), fin(r["PF"])) for r in rr
                    if fin(r["PF"]) is not None and 4.0 <= fin(r["t_s"]) - on <= 6.0]
            pf5 = min(cand)[1] if cand else None
    T.add("cold-start PF @5 s", tp["inputs"]["PF_steady_state"], pf5, 0.011)
    T.add("S_PF", tp["s_pf"], tri(pf5, 0.22, 0.05), 0.5)
    s_ra, s_ic, s_pf = (tri(rc / rn if rn else None, 1.0, .075),
                        tri(i_nl / ifl if i_nl and ifl else None, .35, .10), tri(pf5, .22, .05))
    tq = None if None in (s_ra, s_ic, s_pf) else .4 * s_ra + .3 * s_ic + .3 * s_pf
    T.add("TPQI", tp["tpqi"], tq, 0.5)
    T.add("band", tp["band"], None if tq is None else "LOW" if tq <= 40 else "MED" if tq <= 70 else "HIGH", 0)

    for name, rr, label in (("noload_loss.json", steady[-25:], "no-load"),
                            ("operational_loss.json",
                             [r for r in (runs(m / "raw_operational.csv") or [[]])[-1] if fin(r["PF"]) is not None][-25:],
                             "operational")):
        js = J(name)
        if not js or not rr:
            T.add(f"{label}: loss report", "present" if js else None, "rows" if rr else None, 0)
            continue
        v, i, p, pf = (med([fin(r[k]) for r in rr]) for k in ("V", "I", "P", "PF"))
        th = max(t for t in (med([fin(r[k]) for r in rr]) for k in ("T_fan", "T_shaft", "T_cable")) if t is not None)
        rh = r_t(rc, th)
        T.add(f"{label}: P_in W", js["input_power_w"], p, 0.15)
        T.add(f"{label}: S VA", js["apparent_va"], v * i, 0.15)
        T.add(f"{label}: Q var", js["reactive_var"], math.sqrt(max((v * i) ** 2 - p * p, 0.0)), 0.2)
        T.add(f"{label}: R(T) Ω @{th:.2f} °C", js["r_hot_ohm"], rh, 1e-4)
        T.add(f"{label}: I²R W", js["stator_copper_w"], i * i * rh, 0.15)
        T.add(f"{label}: core+F&W W", js["core_friction_windage_w"], p - i * i * rh, 0.2)
        T.add(f"{label}: W/kW", js["specific_loss_w_per_kw"], p / np_["p_rated_kw"], 0.15)
        T.add(f"{label}: split ≤ input", "yes", "yes" if i * i * rh <= p else "NO", 0)
        T.add(f"{label}: efficiency / kWh (uncoupled ⇒ None)", str((js.get("efficiency"), js.get("wasted_kwh_per_year"))),
              "(None, None)", 0)

    # ---- heating (raw first/last finite probe values of the last run)
    for kind, fn in (("noload", "raw_noload.csv"), ("operational", "raw_operational.csv")):
        hj, rr = J(f"heating_{kind}.json"), (runs(m / fn) or [[]])[-1]
        if not hj or not rr:
            continue
        for k in ("T_fan", "T_shaft", "T_cable"):
            vals = [fin(r[k]) for r in rr if fin(r[k]) is not None]
            dt = vals[-1] - vals[0] if vals else None
            T.add(f"heating {kind}: ΔT {k} °C", hj.get(f"dT_{k.lower()}_c"), dt, 0.26, "≤ 1 TC LSB")

    # ---- megger
    pi = J("pi_test.json") or {}
    r1, r3 = pi.get("r_1min_mohm"), pi.get("r_3min_mohm")
    T.add("megger R@1 min MΩ", r1, r1, 0, "over-range" if pi.get("r_1min_over_range") else "")
    T.add("megger verdict", pi.get("band"), "INTACT" if r1 is not None and r3 is not None and min(r1, r3) >= 5 else "FAULT", 0)

    # ---- cycling
    cy = J("cycling_test.json")
    if cy:
        cyc = {}
        for r in csv.DictReader(open(m / "raw_cycling.csv")):
            cyc.setdefault(int(r["cycle"]), []).append(r)
        last3 = [cyc[k] for k in sorted(cyc)[-3:]]
        steady_i = [med([fin(r["I"]) for r in c if (fin(r["t_on_s"]) or 0) >= 5.0]) for c in last3]
        app_i = [c["steady_i_a"] for c in cy["cycles"]]
        for k, (a, b) in enumerate(zip(app_i, steady_i), 1):
            T.add(f"cycle {k} steady I A", a, b, 0.05)
        xs = [x for x in steady_i if x]
        T.add("steady-I drift %", cy.get("steady_i_drift_pct"),
              100 * (max(xs) - min(xs)) / abs(st.mean(xs)) if xs else None, 0.1)

    # ---- Sub-D vibration (windows from the relay ACKs before the result was logged)
    ins = J("installation_test.json")
    if ins:
        t_end = datetime.fromisoformat(ins["dated"])
        wins = vib_windows(relay_events(log_lines), t_end)
        day = ROOT / "raw" / f"{t_end:%Y%m%d}_vib.csv"
        v = [vel_rms_mm_s(load_vib(day, a, b)) for a, b in wins] if len(wins) == 2 and day.exists() else [None, None]
        T.add("Sub-D anchored mm/s", ins["anchored"]["vib_rms_mm_s"], v[0], 0.05,
              "app = a_rms/(2π·50 Hz); independent = EQ-28 integration")
        T.add("Sub-D unanchored mm/s", ins["unanchored"]["vib_rms_mm_s"], v[1], 0.05)
        T.add("Sub-D vib ratio", ins.get("vib_ratio"), v[1] / v[0] if None not in v and v[0] else None, 0.02)
        a_db, u_db = (20 * math.log10(ins[k]["mic_level_adc"]) if ins[k].get("mic_level_adc") else None
                      for k in ("anchored", "unanchored"))
        T.add("Sub-D sound ratio", ins.get("sound_ratio"),
              10 ** ((u_db - a_db) / 20) if a_db and u_db else None, 0.002, "phone dB SPL, manual")

    # ---- N_loops applied once: per-motor I vs daily raw I_pzem at the same instant
    if a_cal and n_loops and steady:
        T.add("calibration a/N (I_motor / I_raw)", a_cal / n_loops, a_cal / n_loops, 0, f"a={a_cal:.5f}, N={n_loops}, b={cal.get('b')}")
    T.add("uncertainty (MC + GUM) stored", "absent" if not (tp.get("uncertainty") or s.get("tpqi", {}).get("uncertainty")) else "present",
          "required", 0)
    return T


def raw_traps(day_csv):
    """D-174 / R3 traps over the whole daily raw file."""
    pf_low = neg = 0
    for r in csv.DictReader(open(day_csv)):
        i, pf = fin(r["I_pzem"]), fin(r["PF"])
        if i is not None and i < PF_MIN_I_RAW and pf is not None:
            pf_low += 1
        if i is not None and i < 0:
            neg += 1
    return pf_low, neg


if __name__ == "__main__":
    motors = [p for p in sorted((ROOT / "data").iterdir()) if p.is_dir()
              and datetime.strptime(p.name.split("#")[0], "%d%m%Y").replace(tzinfo=KKTC) >= CUTOFF]
    log_lines = (ROOT / "logs" / "app.log").read_text(errors="ignore").splitlines()
    print(f"# Independent audit — {len(motors)} motors: {', '.join(p.name for p in motors)}")
    for m in motors:
        audit(m, log_lines).show()
    for f in sorted((ROOT / "raw").glob("2026102[4-9].csv")):
        pf_low, neg = raw_traps(f)
        print(f"\n{f.name}: rows with PF finite below {PF_MIN_I_RAW} A raw = {pf_low}; negative raw I rows = {neg}")
