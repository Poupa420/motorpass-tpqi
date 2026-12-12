"""QR sticker: identity only (D-233). History never goes in the QR code.

Payload `TPQI1:<ID>;<manufacturer>;<kW>kW;<V>V;<rpm>rpm` (≈ 55 characters), error correction H.
The ID is printed in large text under the code so it can be typed if the code is damaged.
"""

from __future__ import annotations

import io
import re
from pathlib import Path

import segno
from PIL import Image

from app.brand import HEX, PRODUCT, font_path

from . import ids

_ID_IN_TEXT = re.compile(r"TPQI[-\s]?[0-9A-Z]{5}[-\s]?[0-9A-Z]{5}[-\s]?[0-9A-Z]", re.I)


def payload(card: dict) -> str:
    i = card["identity"]
    n = i.get("nameplate") or {}
    parts = [f"TPQI1:{card['motor_id']}", (i.get("manufacturer") or "")[:16]]
    for k, unit in (("p_rated_kw", "kW"), ("v_rated_v", "V"), ("speed_rpm", "rpm")):
        if n.get(k):
            parts.append(f"{n[k]:g}{unit}")
    return ";".join(parts)


def id_from_text(text: str) -> str:
    """Motor ID from anything a scanner or phone returns (payload, bare ID, ID inside other text)."""
    m = _ID_IN_TEXT.search(text or "")
    if not m:
        raise ValueError("No MotorPass ID found in the scanned code.")
    return ids.parse(m.group(0))


def qr_image(card: dict, scale: int = 10) -> Image.Image:
    q = segno.make(payload(card), error="h", micro=False)
    buf = io.BytesIO()
    q.save(buf, kind="png", scale=scale, border=4, dark=HEX["jet_black"], light="#FFFFFF")
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def sticker_png(card: dict, out: Path) -> Path:
    """80 × 40 mm sticker at 300 dpi: QR left, product name, large ID, rating, warning band."""
    from PIL import ImageDraw, ImageFont

    dpi = 300
    w, h = int(80 / 25.4 * dpi), int(40 / 25.4 * dpi)
    im = Image.new("RGB", (w, h), HEX["signal_white"])
    d = ImageDraw.Draw(im)
    band = int(h * 0.17)
    d.rectangle([0, 0, w, band], fill=HEX["anthracite"])
    d.rectangle([0, band, w, band + 6], fill=HEX["signal_yellow"])

    def font(key: str, px: int):
        p = font_path(key)
        return ImageFont.truetype(str(p), px) if p else ImageFont.load_default()

    d.text((24, band // 2), f"{PRODUCT} motor card", font=font("heading", int(band * 0.55)), fill="white", anchor="lm")
    qr = qr_image(card, scale=8)
    side = h - band - 30
    qr = qr.resize((side, side), Image.NEAREST)
    im.paste(qr, (14, band + 18))
    x = side + 34
    mid = card["motor_id"]
    d.text((x, band + 40), "MOTOR ID", font=font("body_bold", 30), fill=HEX["anthracite"])
    d.text((x, band + 78), mid[:10], font=font("mono_bold", 58), fill=HEX["jet_black"])
    d.text((x, band + 142), mid[11:], font=font("mono_bold", 58), fill=HEX["jet_black"])
    n = card["identity"].get("nameplate") or {}
    line = " · ".join(str(s) for s in (card["identity"].get("manufacturer"), n.get("p_rated_kw") and f"{n['p_rated_kw']:g} kW",
                                       n.get("v_rated_v") and f"{n['v_rated_v']:g} V") if s)
    d.text((x, band + 222), line or "nameplate not recorded", font=font("body", 30), fill=HEX["anthracite"])
    for k, t in enumerate(("Do not remove. Fix to the terminal-box lid", "or a foot, never on the winding.")):
        d.text((x, h - 54 + 28 * k), t, font=font("body", 22), fill="#5B6670", anchor="ls")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, dpi=(dpi, dpi))
    return out


def decode(image: Image.Image) -> list[str]:
    """All QR texts found in an image (webcam frame or photo). Offline (zxing-cpp)."""
    import zxingcpp

    return [r.text for r in zxingcpp.read_barcodes(image)]
