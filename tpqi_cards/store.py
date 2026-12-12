"""Local card store: a folder of `<ID>.tpqi.json` files (the truth) + a rebuildable SQLite index (D-233).

Nothing is ever deleted. Every overwrite first copies the previous revision to `.history/<ID>/rev<N>.json`.
Import/export works with any file copy (USB stick, shared folder, e-mail): no server, no account.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import card as C
from . import ids


@dataclass
class ImportResult:
    status: str          # NEW | UPDATED | UNCHANGED | CONFLICT | REFUSED
    motor_id: str | None
    message: str
    findings: list[str]


class CardStore:
    def __init__(self, folder: Path):
        self.dir = Path(folder)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = self.dir / "index.sqlite"

    # ------------------------------------------------------------------ files
    def path(self, motor_id: str) -> Path:
        return self.dir / f"{ids.parse(motor_id)}.tpqi.json"

    def exists(self, motor_id: str) -> bool:
        return self.path(motor_id).exists()

    def load(self, motor_id: str) -> dict:
        return json.loads(self.path(motor_id).read_text(encoding="utf-8"))

    def save(self, card: dict) -> Path:
        C.validate(card)
        p = self.path(card["motor_id"])
        if p.exists():
            old = json.loads(p.read_text(encoding="utf-8"))
            if old.get("body_sha256") == card.get("body_sha256"):
                return p
            h = self.dir / ".history" / card["motor_id"]
            h.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, h / f"rev{old.get('card_revision', 0)}.json")
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(card, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)                       # atomic on the same disk: a power cut never leaves half a card
        self._index_one(card, p)
        return p

    def all_ids(self) -> list[str]:
        return sorted(p.name.split(".")[0] for p in self.dir.glob("TPQI-*.tpqi.json"))

    # ------------------------------------------------------------------ index (cache only)
    def _conn(self):
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE IF NOT EXISTS motors (motor_id TEXT PRIMARY KEY, manufacturer TEXT, model TEXT, "
                    "serial TEXT, p_rated_kw REAL, sessions INTEGER, last_date TEXT, revision INTEGER, path TEXT)")
        return con

    def _index_one(self, card: dict, p: Path) -> None:
        i = card["identity"]
        last = card["sessions"][-1]["date"] if card["sessions"] else None
        with self._conn() as con:
            con.execute("INSERT OR REPLACE INTO motors VALUES (?,?,?,?,?,?,?,?,?)",
                        (card["motor_id"], i.get("manufacturer"), i.get("model"), i.get("serial"),
                         (i.get("nameplate") or {}).get("p_rated_kw"), len(card["sessions"]), last,
                         card["card_revision"], str(p)))
        con.close()

    def rebuild_index(self) -> int:
        self.db.unlink(missing_ok=True)
        n = 0
        for mid in self.all_ids():
            self._index_one(self.load(mid), self.path(mid))
            n += 1
        return n

    def search(self, text: str = "") -> list[dict]:
        con = self._conn()
        con.row_factory = sqlite3.Row
        q = f"%{text.strip()}%"
        rows = con.execute("SELECT * FROM motors WHERE motor_id LIKE ? OR manufacturer LIKE ? OR model LIKE ? "
                           "OR serial LIKE ? ORDER BY last_date DESC", (q, q, q, q)).fetchall()
        con.close()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ import / export
    def import_card(self, incoming: dict) -> ImportResult:
        findings = C.verify(incoming)
        try:
            mid = ids.parse(incoming.get("motor_id", ""))
        except ValueError as e:
            return ImportResult("REFUSED", None, str(e), findings)
        if C.major(incoming.get("schema_version", "0")) > C.major(C.SCHEMA_VERSION):
            return ImportResult("REFUSED", mid, "This card was made by newer MotorPass software. Update the "
                                "software to import it.", findings)
        if any(f.startswith("Card structure") for f in findings):
            return ImportResult("REFUSED", mid, "The file is damaged or is not a MotorPass card.", findings)
        if not self.exists(mid):
            self.save(incoming)
            return ImportResult("NEW", mid, "New motor added to this workshop.", findings)
        local = self.load(mid)
        if C.canonical(_core_identity(local)) != C.canonical(_core_identity(incoming)):
            p = self.dir / f"{mid}.conflict-{C.now().replace(':', '')}.json"
            p.write_text(json.dumps(incoming, indent=1, ensure_ascii=False), encoding="utf-8")
            return ImportResult("CONFLICT", mid, "Same motor ID but the nameplate or serial is different. Both "
                                "versions were kept; the technician must decide.", findings)
        have = {s["uuid"] for s in local["sessions"]}
        extra = [s for s in incoming["sessions"] if s["uuid"] not in have]
        altered = [s for s in extra if not C.session_intact(s)]
        extra = [s for s in extra if C.session_intact(s)]      # an altered session is never merged (no laundering)
        findings += [f"Session {s['session_id']} was changed after recording: NOT imported." for s in altered]
        if not extra:
            return ImportResult("UNCHANGED", mid, "This card has no new test sessions.", findings)
        merged = dict(local)
        merged["sessions"] = sorted(local["sessions"] + extra, key=lambda s: (s["date"], s["uuid"]))
        merged["card_revision"] = max(local["card_revision"], incoming["card_revision"]) + 1
        self.save(C.seal(merged))
        return ImportResult("UPDATED", mid, f"{len(extra)} test session(s) added from the imported card.", findings)

    def import_file(self, path: Path) -> ImportResult:
        path = Path(path)
        try:
            if path.suffix.lower() == ".zip":
                with zipfile.ZipFile(path) as z:
                    names = [n for n in z.namelist() if n.endswith(".tpqi.json")]
                    if len(names) != 1:
                        return ImportResult("REFUSED", None, "The ZIP must contain exactly one motor card.", [])
                    bad = _check_sums(z)
                    data = json.loads(z.read(names[0]).decode("utf-8"))
                r = self.import_card(data)
                r.findings = bad + r.findings
                return r
            return self.import_card(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            return ImportResult("REFUSED", None, f"Could not read the file: {e}", [])

    def export(self, motor_id: str, dest: Path, extras: list[Path] | None = None) -> Path:
        """`<ID>.tpqi.json` into dest, or a ZIP (card + extras + SHA256SUMS.txt) when extras are given."""
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        src = self.path(motor_id)
        if not extras:
            out = dest / src.name
            shutil.copy2(src, out)
            return out
        out = dest / f"{ids.parse(motor_id)}_{C.now()[:10]}.tpqi.zip"
        sums = []
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for f in [src, *extras]:
                b = Path(f).read_bytes()
                z.writestr(Path(f).name, b)
                sums.append(f"{hashlib.sha256(b).hexdigest()}  {Path(f).name}")
            z.writestr("SHA256SUMS.txt", "\n".join(sums) + "\n")
        return out


def _core_identity(card: dict) -> dict:
    i = card.get("identity", {})
    return {"manufacturer": i.get("manufacturer"), "serial": i.get("serial"), "nameplate": i.get("nameplate")}


def _check_sums(z: zipfile.ZipFile) -> list[str]:
    if "SHA256SUMS.txt" not in z.namelist():
        return ["ZIP has no checksum list."]
    out = []
    for line in z.read("SHA256SUMS.txt").decode().splitlines():
        h, _, name = line.partition("  ")
        if name in z.namelist() and hashlib.sha256(z.read(name)).hexdigest() != h:
            out.append(f"File {name} in the ZIP was changed after export.")
    return out
