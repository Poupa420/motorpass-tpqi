"""MotorPass engineering report PDF (ReportLab platypus, offline, no browser). D-232."""

from __future__ import annotations

import hashlib
import subprocess
from datetime import datetime
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.brand import HEX, METHOD, PRODUCT, VERDICT_COLOUR, font_path
from app.config import KKTC_TZ

from . import analysis as A
from .figures import Fig

_FONTS = {"MP": "body", "MP-B": "body_bold", "MP-H": "heading", "MP-M": "mono"}
for _name, _key in _FONTS.items():
    _fp = font_path(_key)
    if _fp and _name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(_name, str(_fp)))
_HAVE = all(n in pdfmetrics.getRegisteredFontNames() for n in _FONTS)
F_BODY, F_BOLD, F_HEAD, F_MONO = ("MP", "MP-B", "MP-H", "MP-M") if _HAVE else ("Helvetica", "Helvetica-Bold",
                                                                                 "Helvetica-Bold", "Courier")
C = {k: colors.HexColor(v) for k, v in HEX.items()}
ST = {
    "body": ParagraphStyle("body", fontName=F_BODY, fontSize=9.2, leading=12.6, alignment=TA_LEFT),
    "small": ParagraphStyle("small", fontName=F_BODY, fontSize=7.6, leading=10, textColor=colors.HexColor("#4A5055")),
    "h1": ParagraphStyle("h1", fontName=F_HEAD, fontSize=16, leading=20, spaceBefore=4, spaceAfter=6,
                         textColor=C["anthracite"]),
    "h2": ParagraphStyle("h2", fontName=F_HEAD, fontSize=11.5, leading=15, spaceBefore=8, spaceAfter=3,
                         textColor=C["anthracite"]),
    "cell": ParagraphStyle("cell", fontName=F_BODY, fontSize=7.6, leading=9.4),
    "cellb": ParagraphStyle("cellb", fontName=F_BOLD, fontSize=7.6, leading=9.4),
    "title": ParagraphStyle("title", fontName=F_HEAD, fontSize=26, leading=31, textColor=C["anthracite"]),
}


def _p(text, style="body"):
    return Paragraph(str(text), ST[style])


def _table(rows, widths, header=True, zebra=True):
    data = [[_p(c, "cellb" if (header and i == 0) else "cell") for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#B9BCBE")),
             ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 2),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), C["light_grey"])]
    if zebra:
        style += [("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F4F4")])]
    t.setStyle(TableStyle(style))
    return t


def _status_box(label: str, text: str):
    col = colors.HexColor(VERDICT_COLOUR.get(label, "#6E7378"))
    t = Table([[_p(f"<font color='white'><b>{label}</b></font>", "cell"), _p(text, "cell")]], colWidths=[38 * mm, 132 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), col), ("BOX", (0, 0), (-1, -1), 0.6, col),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 4),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    return t


def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              cwd=Path(__file__).parent, timeout=5).stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _decorate(title: str, stamp: str):
    def draw(canvas, doc):
        w, h = A4
        canvas.saveState()
        canvas.setFillColor(C["anthracite"])
        canvas.rect(0, h - 14 * mm, w, 14 * mm, stroke=0, fill=1)
        canvas.setFillColor(C["signal_yellow"])
        canvas.rect(0, h - 15 * mm, w, 1 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont(F_HEAD, 11)
        canvas.drawString(15 * mm, h - 9 * mm, f"{PRODUCT}  ·  {METHOD} engineering report")
        canvas.setFont(F_BODY, 8)
        canvas.drawRightString(w - 15 * mm, h - 9 * mm, title)
        canvas.setFillColor(colors.HexColor("#5B6670"))
        canvas.setFont(F_BODY, 7)
        canvas.drawString(15 * mm, 9 * mm, f"Generated {stamp} from recorded data only. No simulated or estimated "
                                           "values are shown as measurements.")
        canvas.drawRightString(w - 15 * mm, 9 * mm, f"page {doc.page}")
        canvas.restoreState()
    return draw


def _fig_block(f: Fig, width=170 * mm):
    from PIL import Image as PILImage
    with PILImage.open(f.path) as im:
        w, h = im.size
    img = Image(str(f.path), width=width, height=width * h / w)
    cap = _p(f"<b>Figure {f.id}: {f.title}</b> [{f.klass}]<br/><b>Question:</b> {f.question}<br/>"
             f"<b>Limitations:</b> {f.limitation}", "small")
    return KeepTogether([img, Spacer(1, 2), cap, Spacer(1, 8)])


FEATURE_LABELS = {
    "mains_v": "Supply voltage during runs", "p_in_w": "Input power, uncoupled (all of it is loss)",
    "i_a": "Line current", "pf": "Power factor", "i_over_in": "Current / nameplate current",
    "r_cold_ohm": "Winding resistance, cold", "ir_1min_mohm": "Insulation resistance, 1 min",
    "run_cap_uf": "Run capacitor", "vib_rms_mg": "Vibration RMS (acceleration)",
    "vib_em_share": "Magnetic (100 Hz) share of vibration", "t_cable_rise_k": "Housing temperature rise",
    "sat_exponent": "Saturation exponent n (I ∝ V^n)",
}


def _fmt(v, nd=3):
    if v is None:
        return "—"
    a = abs(v)
    return f"{v:.0f}" if a >= 100 else (f"{v:.1f}" if a >= 10 else f"{v:.{nd}g}")


def features_table(feats: dict[str, dict], motors: list[str]):
    rows = [["Quantity", "Unit"] + [m for m in motors] + ["Method / note"]]
    for k, lab in FEATURE_LABELS.items():
        f0 = feats[motors[0]][k]
        cells = []
        for m in motors:
            f = feats[m][k]
            cells.append("not measured" if f["value"] is None else
                         _fmt(f["value"]) + (f" ± {_fmt(f['u'], 2)}" if f.get("u") not in (None, 0) else ""))
        note = f0["method"] + (f"; {f0['note']}" if f0.get("note") else "")
        if any(feats[m][k].get("note") and feats[m][k]["value"] is None for m in motors):
            note += "; " + "; ".join(f"{m[-2:]}: {feats[m][k]['note']}" for m in motors
                                     if feats[m][k]["value"] is None and feats[m][k].get("note"))
        rows.append([lab, f0["unit"]] + cells + [note])
    w_m = 26 * mm
    return _table(rows, [36 * mm, 11 * mm] + [w_m] * len(motors) + [(170 - 47 - 26 * len(motors)) * mm])


CALCS = [
    ["Line current", "I = (I_raw / N_loops) · a", "N_loops = 9 CT turns, a = calibration gain (through-origin fit to "
     "clamp-meter readings)", "A"],
    ["Input power", "P = (P_raw / N_loops) · a", "same calibration as current", "W"],
    ["Run statistic", "median of 5 Hz frames, first 3 s skipped", "robust SD = 1.4826 · median|x − median|", "as quantity"],
    ["Same-condition set", "|V_run − V_ref| ≤ 3 V", "V_ref = voltage of the motor's 240 s run (tolerance UNSOURCED)", "V"],
    ["Specific input power", "P / P_rated", "for the repeatability comparison only, not a rating", "W/kW"],
    ["Saturation exponent", "n = slope of ln I on ln V", "least squares over variac plateaus; u = slope standard error", "1"],
    ["Vibration RMS", "√(var a_x + var a_y + var a_z) per 1 s", "acceleration in mg (1 mg = 9.81 mm/s²)", "mg"],
    ["Magnetic share", "Σ PSD(|100 − fs| − 1.0 … + 1.6 Hz) / Σ PSD(> 0.2 Hz)", "Welch, 512-sample segments", "1"],
]

LIMITATIONS = [
    "Three motors, one test day each. Every baseline is PROVISIONAL. No day-to-day repeatability exists yet, so the "
    "run-to-run spread underestimates the real uncertainty of a future comparison.",
    "All runs are uncoupled (no load). Input power is total no-load loss. It is not a running loss, not an efficiency, "
    "and no energy cost is derived from it.",
    "The no-load rotational-loss estimate (EQ-41) is not reported here; its friction/windage intercept is NOT RESOLVED "
    "from the available voltage steps.",
    "Vibration is acceleration sampled at ~99 Hz: components above ~49.5 Hz are folded. No velocity (mm/s) values, no "
    "bearing-defect frequencies and no severity class are given.",
    "Housing thermocouples are not winding temperatures and the runs are much shorter than the thermal time constant.",
    "Differences between motors reflect design, rating and capacitor, not repair quality. No ranking is given.",
    "Motor #2 and #3 topology records conflict (run capacitor measured on a motor recorded as capacitor-start): "
    "UNVERIFIED until checked at the workshop.",
    "Withdrawn and not used: efficiency of any kind, energy/TL figures, 'strict lower bound on running waste', TPQI v1 "
    "score as a verdict, coast-down ranking, phone sound levels.",
]


def _date(m: str) -> str:
    d = A.day_of(m)
    return datetime(int(d[:4]), int(d[4:6]), int(d[6:])).strftime("%d %b %Y")


def comparison_block(card: dict) -> list:
    """Section 5 from the motor's card: the latest session against its own baseline."""
    last = card["sessions"][-1] if card.get("sessions") else None
    cmp_ = (last or {}).get("comparison")
    out = [_p(f"Motor ID {card['motor_id']}. Baseline: {card['baseline']['status']}. "
              f"Sessions on the card: {len(card['sessions'])}.", "body"), Spacer(1, 4)]
    if not cmp_:
        return out + [_status_box("INSUFFICIENT DATA", "This is the motor's first session on its card: it becomes the "
                                  "provisional baseline. The next comparable session will be compared with it.")]
    out += [_status_box(cmp_["overall"], f"Overall, against session {cmp_['against_session']}. {cmp_['note']}"),
            Spacer(1, 4)]
    rows = [["Quantity", "Baseline", "This session", "Verdict", "Reason"]]
    for r in cmp_["features"]:
        def f(v):
            return "—" if v is None else _fmt(v)
        rows.append([r["label"], f(r.get("baseline")) + f" {r['unit']}", f(r.get("new")) + f" {r['unit']}",
                     f"<b>{r['verdict']}</b>", r.get("reason", "") + (f"; {r['check']}" if r.get("check") else "")])
    t = _table(rows, [36 * mm, 22 * mm, 22 * mm, 26 * mm, 64 * mm])
    return out + [t]


def build(out_pdf: Path, figs: list[Fig], motors: list[str], inventory_rows: list[list[str]] | None,
          sources: list[Path], title: str, card: dict | None = None) -> Path:
    stamp = datetime.now(KKTC_TZ).strftime("%Y-%m-%d %H:%M")
    dates = ", ".join(sorted({_date(m) for m in motors}))
    feats = {m: A.motor_features(m) for m in motors}
    doc = SimpleDocTemplate(str(out_pdf), pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm,
                            topMargin=22 * mm, bottomMargin=16 * mm, title=title, author=f"{PRODUCT} Workshop",
                            subject=f"{METHOD} engineering report")
    s: list = []
    # ---- cover
    s += [Spacer(1, 30 * mm), _p(title, "title"), Spacer(1, 4 * mm),
          _p(f"{METHOD} test-station engineering report, generated automatically from the recorded data of "
             f"{dates}.", "body"), Spacer(1, 8 * mm)]
    rows = [["Motor", "Manufacturer", "Rated", "Nameplate I_N", "Insulation class", "Tested"]]
    for m in motors:
        n = A.nameplate(m)
        rows.append([m, n.get("manufacturer") or "not recorded", f"{n.get('p_rated_kw')} kW, {n.get('v_rated_v'):g} V",
                     f"{n.get('i_rated_a')} A", n.get("insulation_class") or "—", f"{_date(m)}, uncoupled"])
    s += [_table(rows, [26 * mm, 30 * mm, 30 * mm, 26 * mm, 26 * mm, 32 * mm]), Spacer(1, 8 * mm),
          _status_box("PROVISIONAL", "Values below are a fingerprint from this session, not a diagnosis. "
                      "Same-day repeatability only."),
          Spacer(1, 3 * mm),
          (_status_box(((card or {}).get("sessions") or [{}])[-1].get("comparison", {}).get("overall", "INSUFFICIENT DATA"),
                       "Condition against this motor's own baseline: see section 5.")
           if card and len(card.get("sessions", [])) > 1 else
           _status_box("INSUFFICIENT DATA", "Condition change since baseline: cannot be assessed (no second session).")),
          Spacer(1, 10 * mm),
          _p(f"Software {PRODUCT} Workshop, commit {_commit()}. Calibration {A.calibration(A.day_of(motors[0]))['file']}. "
             f"Raw files are opened read-only; their SHA-256 is listed in the provenance section.", "small"),
          PageBreak()]
    # ---- 1 summary
    s += [_p("1  Measured values with uncertainty", "h1"),
          _p("Each value is a median over steady runs at the same supply voltage (within 3 V). The ± figure is the "
             "standard deviation between runs on the same day (k = 1). Missing values are shown as 'not measured', "
             "never as zero."), Spacer(1, 4), features_table(feats, motors), PageBreak()]
    # ---- 2 data quality
    s += [_p("2  Data inventory and quality", "h1")]
    if inventory_rows:
        s += [_table(inventory_rows, [34 * mm, 18 * mm, 18 * mm, 100 * mm]), Spacer(1, 6)]
    s += [_fig_block(f) for f in figs if f.id == "Q"]
    # ---- 3 figures
    s += [PageBreak(), _p("3  Engineering figures", "h1"),
          _p("Only figures that answer a stated engineering question are included; each carries its limitations. "
             "Rejected as unsupported: efficiency, energy cost, loss bars, score bars, rankings, velocity plots, "
             "bearing frequencies, correlation maps across three motors.")]
    s += [_fig_block(f) for f in figs if f.id != "Q"]
    if len(motors) > 1:
        rep = A.repeatability()
        rows = [["Motor", "Rated kW", "V_ref (V)", "Runs", "P_in/kW median", "Within-motor SD", "CV %"]]
        rows += [[r.motor, f"{r.kW:g}", f"{r.V_ref:.1f}", str(r.n_runs), f"{r.P_per_kW_median:.1f}",
                  f"{r.within_sd:.2f}", f"{r.cv_pct:.2f}"] for r in rep.itertuples()]
        s += [KeepTogether([_p("Table 3.1  Repeatability vs between-motor spread (W/kW)", "h2"),
                            _table(rows, [26 * mm, 18 * mm, 20 * mm, 14 * mm, 30 * mm, 30 * mm, 18 * mm])])]
    # ---- 4 calculations
    s += [PageBreak(), _p("4  Calculation table", "h1"),
          _table([["Quantity", "Formula", "Inputs / notes", "Unit"]] + CALCS, [32 * mm, 50 * mm, 70 * mm, 18 * mm])]
    for m in motors:
        vs = A.variac_steps(m)
        if "exponent_n" not in vs:
            continue
        rows = [["V (V)", "I (A)", "P_in (W)", "PF", "frames", "source"]]
        rows += [[f"{p['V']:.1f}", f"{p['I']:.2f}", f"{p['P']:.0f}", f"{p['PF']:.2f}", str(p["n"]), p["source"]]
                 for p in vs["points"]]
        s += [_p(f"Table 4.1  Voltage steps, {m}: n = {vs['exponent_n']:.2f} ± {vs['exponent_u']:.2f}", "h2"),
              _table(rows, [20 * mm, 20 * mm, 22 * mm, 16 * mm, 18 * mm, 74 * mm])]
    # ---- 5 comparison + limitations
    s += [_p("5  Comparison with the motor's own baseline", "h1")]
    s += comparison_block(card) if card else [
        _status_box("INSUFFICIENT DATA", "Each motor has one session. The comparison (verdicts CONSISTENT / CHANGED / "
                    "NOT COMPARABLE) is computed automatically once a second session is recorded on the motor's "
                    "MotorPass card.")]
    s += [_p("6  Interpretation and limitations", "h1")]
    lim = list(LIMITATIONS)
    if card and len(card.get("sessions", [])) > 1:
        lim[0] = (f"{len(card['sessions'])} sessions on this motor's card; baseline {card['baseline']['status']}. "
                  "Comparisons use the motor's own baseline only.")
    s += [_p(f"• {t}") for t in lim]
    # ---- 7 provenance
    s += [PageBreak(), _p("7  Provenance", "h1"),
          _table([["File (read-only)", "SHA-256"]] + [[str(p.relative_to(A.ROOT)), sha256(p)] for p in sources],
                 [60 * mm, 110 * mm])]
    deco = _decorate(title, stamp)
    doc.build(s, onFirstPage=deco, onLaterPages=deco)
    return out_pdf
