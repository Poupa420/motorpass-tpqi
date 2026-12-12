"""Permanent motor IDs: TPQI-XXXXX-XXXXX-C (D-233).

Ten Crockford base-32 characters from 50 random bits, plus one check character computed with
the Luhn mod-N algorithm (N = 32) so the check character stays inside the same typeable alphabet
(no I, L, O, U). Luhn mod N catches every single-character error and most adjacent swaps.
"""

from __future__ import annotations

import re
import secrets

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"   # Crockford base-32
N = len(ALPHABET)
_RX = re.compile(r"^TPQI([0-9A-Z]{10})([0-9A-Z])$")


def _check(payload: str) -> str:
    factor, total = 2, 0
    for ch in reversed(payload):
        add = factor * ALPHABET.index(ch)
        factor = 1 if factor == 2 else 2
        total += add // N + add % N
    return ALPHABET[(N - total % N) % N]


def new_id() -> str:
    n = secrets.randbits(50)
    body = "".join(ALPHABET[(n >> (5 * i)) & 31] for i in reversed(range(10)))
    return format_id(body + _check(body))


def format_id(chars11: str) -> str:
    return f"TPQI-{chars11[:5]}-{chars11[5:10]}-{chars11[10]}"


def normalise(text: str) -> str:
    """Accept what a technician types or a scanner reads: any case, spaces/hyphens, O→0, I/L→1."""
    s = re.sub(r"[\s\-_.]", "", text.upper())
    s = s.translate(str.maketrans({"O": "0", "I": "1", "L": "1"}))
    if s.startswith("TPQ1"):            # 'TPQI' after the I→1 mapping
        s = "TPQI" + s[4:]
    return s


def parse(text: str) -> str:
    """Return the canonical ID or raise ValueError with a plain-language reason."""
    s = normalise(text)
    m = _RX.match(s)
    if not m:
        raise ValueError("This is not a motor ID. It should look like TPQI-7K3M9-QX2HD-8.")
    body, chk = m.group(1), m.group(2)
    if any(c not in ALPHABET for c in body + chk):
        raise ValueError("The ID contains a letter that is never used (U). Check the sticker again.")
    if _check(body) != chk:
        raise ValueError("The last character does not match. One character was probably typed wrong.")
    return format_id(body + chk)


def is_valid(text: str) -> bool:
    try:
        parse(text)
        return True
    except ValueError:
        return False
