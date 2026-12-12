"""python -m tpqi_cards {from-folder|sticker|verify|import|export|list} …   (offline)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import card as C
from . import qr
from .store import CardStore


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="tpqi_cards")
    ap.add_argument("--cards", type=Path, default=Path.home() / "Desktop/TPQI_Data/cards", help="card folder")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("from-folder", help="register a motor from a DDMMYYYY#N session folder")
    f.add_argument("folder", type=Path)
    s = sub.add_parser("sticker", help="write the QR sticker PNG")
    s.add_argument("motor_id")
    s.add_argument("--out", type=Path, default=Path("."))
    v = sub.add_parser("verify")
    v.add_argument("file", type=Path)
    i = sub.add_parser("import")
    i.add_argument("file", type=Path)
    e = sub.add_parser("export")
    e.add_argument("motor_id")
    e.add_argument("dest", type=Path)
    e.add_argument("--with", dest="extras", type=Path, nargs="*")
    sub.add_parser("list")
    a = ap.parse_args(argv)
    st = CardStore(a.cards)
    if a.cmd == "from-folder":
        from .from_session import card_from_folder
        c = card_from_folder(a.folder)
        print(st.save(c), c["motor_id"])
    elif a.cmd == "sticker":
        print(qr.sticker_png(st.load(a.motor_id), a.out / f"{a.motor_id}_sticker.png"))
    elif a.cmd == "verify":
        print("\n".join(C.verify(json.loads(a.file.read_text()))) or "card intact")
    elif a.cmd == "import":
        r = st.import_file(a.file)
        print(r.status, r.motor_id, r.message, *r.findings, sep="\n")
    elif a.cmd == "export":
        print(st.export(a.motor_id, a.dest, a.extras))
    else:
        for r in st.search():
            print(r["motor_id"], r["manufacturer"], r["p_rated_kw"], r["sessions"], r["last_date"])


if __name__ == "__main__":
    main()
