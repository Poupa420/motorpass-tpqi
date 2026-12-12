"""MotorPass design language: the single owner of product names, colours and type (D-231).

Used by the PDF reports, the identity cards and QR stickers, the operator UI, and
(copied by value) the CAD render materials. Colours are RAL Classic shades so the
powder coat, the enclosure and the screen match; hex values are the usual sRGB
approximations of each RAL card (approximate: a printed RAL fan deck is the master).
"""

from __future__ import annotations

from pathlib import Path

PRODUCT = "MotorPass"
METHOD = "TPQI"                      # the measurement method the station implements
SOFTWARE = "MotorPass Workshop"
CARD = "MotorPass card"
MODELS = {
    "MP-B1": "MotorPass Station B1 (base)",
    "MP-E1": "MotorPass Station E1 (enhanced = B1 + modules)",
    "MP-WM1": "Water tank and pump module",
    "MP-FM1": "Flow measurement module",
    "MP-PM1": "Pressure measurement module",
    "MP-SM1": "Repositionable sensor mount",
}

# name -> (hex, RAL, role)
PALETTE = {
    "anthracite": ("#383E42", "RAL 7016", "frame powder coat, UI header, report headings"),
    "light_grey": ("#C5C7C4", "RAL 7035", "instrument enclosure (stock enclosure colour), UI panels"),
    "signal_yellow": ("#F9A800", "RAL 1003", "guards and caution only, UI focus ring"),
    "signal_red": ("#A72920", "RAL 3001", "emergency stop and STOP only"),
    "traffic_green": ("#008351", "RAL 6024", "OK / CONSISTENT / instruments ready"),
    "signal_blue": ("#1F4E79", "RAL 5005 (approx.)", "information, links, NOT COMPARABLE"),
    "signal_white": ("#F4F4F4", "RAL 9003", "backgrounds, label ground"),
    "jet_black": ("#0E0E10", "RAL 9005", "text, label print"),
}

HEX = {k: v[0] for k, v in PALETTE.items()}

# Verdict -> colour. One mapping so the screen, the PDF and the card agree.
VERDICT_COLOUR = {
    "CONSISTENT": HEX["traffic_green"],
    "CHANGED": HEX["signal_yellow"],
    "NOT COMPARABLE": HEX["signal_blue"],
    "INSUFFICIENT DATA": "#6E7378",
    "PROVISIONAL": "#6E7378",
    "FAIL": HEX["signal_red"],
}

# Typography: DejaVu (Bitstream Vera licence, redistributable) so every workshop PC renders the same.
FONT_DIR_CANDIDATES = [Path("/usr/share/fonts/truetype/dejavu"), Path(__file__).parent / "fonts"]
FONTS = {
    "heading": "DejaVuSansCondensed-Bold.ttf",
    "body": "DejaVuSans.ttf",
    "body_bold": "DejaVuSans-Bold.ttf",
    "mono": "DejaVuSansMono.ttf",
    "mono_bold": "DejaVuSansMono-Bold.ttf",
}
TYPE_SCALE_PT = {"screen_body": 16, "screen_button": 20, "screen_title": 28, "report_body": 9.5,
                 "report_h1": 18, "report_h2": 12.5, "label_min": 8}


def font_path(key: str) -> Path | None:
    for d in FONT_DIR_CANDIDATES:
        p = d / FONTS[key]
        if p.exists():
            return p
    return None


MPL_STYLE = {
    "font.family": "DejaVu Sans",
    "font.size": 9,
    "axes.edgecolor": HEX["anthracite"],
    "axes.labelcolor": HEX["jet_black"],
    "axes.titleweight": "bold",
    "axes.titlesize": 10,
    "axes.grid": True,
    "grid.color": "#D9DADB",
    "grid.linewidth": 0.6,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.prop_cycle": __import__("cycler").cycler(color=[HEX["anthracite"], "#2E7DB5", "#D98C00", "#5E8C31", "#8C4A8C"]),
    "figure.dpi": 150,
    "savefig.dpi": 200,
    "savefig.bbox": "tight",
}
