"""D-153 (F7): every wall-clock stamp is KKTC-aware.

A naive datetime.now() / date.today() takes the PC's local zone; on a
laptop not set to UTC+3 the report stamps (and the sprint number near
midnight) were 3 h off and carried no offset. ruff's DTZ rules find every
such call; the test fails on any."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_no_naive_now_or_today_in_app_or_scripts():
    r = subprocess.run([sys.executable, "-m", "ruff", "check", "--select", "DTZ005,DTZ011,DTZ001",
                        "--output-format", "concise", "app", "scripts"],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


def test_d159_r_correction_cites_only_the_verified_clause():
    """D-159 (P3): the copper R(T) correction cites IEEE 114-2010 §5.1.5.1.1
    Eq (3), checked against the public archive.org text. "IEEE 112 §5.7.4"
    could not be verified and must not reappear (R2)."""
    hits = [str(p) for p in (ROOT / "app").rglob("*.py") if "5.7.4" in p.read_text(encoding="utf-8")]
    assert hits == []
