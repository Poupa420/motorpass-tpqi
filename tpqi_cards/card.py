"""MotorPass card (`<ID>.tpqi.json`): identity + provisional baseline + append-only sessions (D-233).

Identity never changes after registration. Sessions are appended, never edited; a correction is a new
session record with `corrects` = uuid of the session it corrects. Integrity is tamper-EVIDENT (SHA-256),
not tamper-proof.
"""

from __future__ import annotations

import copy
import hashlib
import json
import uuid
from datetime import datetime
from pathlib import Path

import jsonschema

from app.config import KKTC_TZ

from . import ids

SCHEMA_NAME = "tpqi-motor-card"
SCHEMA_VERSION = "1.0.0"
SCHEMA = json.loads((Path(__file__).parent / "card.schema.json").read_text())
MIN_SESSIONS_FOR_BASELINE = 3     # baseline stays PROVISIONAL below this (plan §5.4)


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _sha(obj) -> str:
    return "sha256:" + hashlib.sha256(canonical(obj)).hexdigest()


def now() -> str:
    return datetime.now(KKTC_TZ).isoformat(timespec="seconds")


def new_card(identity: dict, workshop: str, motor_id: str | None = None) -> dict:
    mid = ids.parse(motor_id) if motor_id else ids.new_id()
    ident = {"registered": now(), "registered_by_workshop": workshop, **identity}
    card = {"schema": SCHEMA_NAME, "schema_version": SCHEMA_VERSION, "card_revision": 1, "motor_id": mid,
            "identity": ident, "baseline": {"status": "NONE", "session_uuids": []}, "sessions": [], "aliases": []}
    return seal(card)


def session_record(*, session_id: str, date: str, workshop: str, purpose: str, conditions: dict, features: dict,
                   quality: dict | None = None, notes: list | None = None, corrects: str | None = None) -> dict:
    return {"session_id": session_id, "uuid": str(uuid.uuid4()), "date": date, "workshop": workshop,
            "purpose": purpose, "conditions": conditions, "features": features,
            "quality": quality or {}, "notes": notes or [], "corrects": corrects}


def append_session(card: dict, session: dict) -> dict:
    """Return a NEW card with the session appended, hashed, compared to the baseline, and resealed."""
    from .compare import compare_sessions  # local import: compare imports nothing from card

    c = copy.deepcopy(card)
    s = copy.deepcopy(session)
    if any(x["uuid"] == s["uuid"] for x in c["sessions"]):
        raise ValueError("this session is already on the card")
    base = baseline_sessions(c)
    s["comparison"] = compare_sessions(base[0], s) if base else None
    s["prev_hash"] = c["sessions"][-1]["hash"] if c["sessions"] else None
    s["hash"] = _sha({k: v for k, v in s.items() if k not in ("hash", "signature")})
    s.setdefault("signature", None)
    c["sessions"].append(s)
    if not c["baseline"]["session_uuids"]:
        c["baseline"] = {"session_uuids": [s["uuid"]], "status": "PROVISIONAL (1 session)"}
    else:
        # A session joins the baseline only if it was comparable AND consistent with it.
        # ponytail: compares against the first baseline session only; pool the baseline sessions' u when n ≥ 3.
        if (s["comparison"] or {}).get("overall") == "CONSISTENT":
            c["baseline"]["session_uuids"].append(s["uuid"])
        n = len(c["baseline"]["session_uuids"])
        c["baseline"]["status"] = (f"PROVISIONAL ({n} session{'s' if n > 1 else ''})"
                                   if n < MIN_SESSIONS_FOR_BASELINE else "ESTABLISHED")
    c["card_revision"] = card["card_revision"] + 1
    return seal(c)


def baseline_sessions(card: dict) -> list[dict]:
    want = card["baseline"].get("session_uuids", [])
    return [s for s in card["sessions"] if s["uuid"] in want]


def seal(card: dict) -> dict:
    card = {k: v for k, v in card.items() if k != "body_sha256"}
    card["body_sha256"] = _sha(card)
    return card


def major(version: str) -> int:
    try:
        return int(str(version).split(".")[0])
    except ValueError:
        return 0


def session_intact(s: dict) -> bool:
    return s.get("hash") == _sha({k: v for k, v in s.items() if k not in ("hash", "signature")})


def verify(card: dict) -> list[str]:
    """Plain-language integrity findings. Empty list = intact."""
    out: list[str] = []
    if major(card.get("schema_version", "0")) > major(SCHEMA_VERSION):
        out.append(f"Card made by newer software (schema {card.get('schema_version')}): read-only here.")
    try:
        jsonschema.validate(card, SCHEMA)
    except jsonschema.ValidationError as e:
        out.append(f"Card structure is not valid: {e.message}")
        return out
    body = {k: v for k, v in card.items() if k != "body_sha256"}
    if card.get("body_sha256") != _sha(body):
        out.append("Card was MODIFIED OUTSIDE A MOTORPASS STATION (card checksum does not match).")
    hashes = {s.get("hash") for s in card["sessions"]}
    for s in card["sessions"]:
        if not session_intact(s):
            out.append(f"Session {s['session_id']} was changed after it was recorded.")
        if s.get("prev_hash") not in hashes | {None}:
            out.append(f"Session {s['session_id']} refers to a missing earlier session (history incomplete).")
    return out


def validate(card: dict) -> None:
    jsonschema.validate(card, SCHEMA)
