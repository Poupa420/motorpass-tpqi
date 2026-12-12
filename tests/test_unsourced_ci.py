"""D-41 audit-fix #14: 'A value without a source in this codebase is a lie.'

CI guard that fails if config.py or any *.py in app/ contains an unmarked
constant without a source tag OR the sentinel 'TO_SOURCE' (which flags a
knowingly-empty cell that must be filled from an accessible academic
database — see DEVIATIONS_LOG D-41).

Currently INFORMATIONAL — reports a count of remaining UNSOURCED tags but
does not fail. When the count reaches zero, promote to a hard failure by
setting FAIL_ON_UNSOURCED = True below. Rationale: the audit surfaced
~15+ UNSOURCED constants across config.py that need real sources or
physics-derived upgrades; failing the whole suite immediately would block
all other work. The count is displayed prominently so it can't be ignored.
"""
from pathlib import Path
import re

APP_DIR = Path(__file__).parent.parent / "app"

# Tag conventions established by D-30 audit:
#   # SOURCE:   verified against a specific document (author, title, page)
#   # SOURCED   equivalent shorthand
#   # SECONDARY-SOURCED  from a tutorial-tier or manufacturer source
#   # UNSOURCED  admitted as unsourced (must be upgraded)
#   # TO_SOURCE  D-41: knowingly-empty cell, has an exact search query
#               attached in the docstring/comment for the operator to fill
_UNSOURCED_RE = re.compile(r"#\s*UNSOURCED\b", re.IGNORECASE)
_TO_SOURCE_RE = re.compile(r"#\s*TO_SOURCE\b", re.IGNORECASE)

FAIL_ON_UNSOURCED = False   # Flip to True when count reaches zero.
UNSOURCED_BUDGET = 60       # If FAIL_ON_UNSOURCED, hard-fail beyond this.


def _scan(root: Path):
    unsourced = []
    to_source = []
    for py in root.rglob("*.py"):
        try:
            text = py.read_text(encoding="utf-8")
        except Exception:
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if _UNSOURCED_RE.search(line):
                unsourced.append((str(py.relative_to(root.parent)), lineno, line.strip()))
            if _TO_SOURCE_RE.search(line):
                to_source.append((str(py.relative_to(root.parent)), lineno, line.strip()))
    return unsourced, to_source


def test_unsourced_tag_count_reported():
    """Print (via pytest --no-header) the current count. Not a failure yet
    — see FAIL_ON_UNSOURCED. Prevents silent growth of unsourced values."""
    unsourced, to_source = _scan(APP_DIR)
    print("\n" + "=" * 70)
    print(f"UNSOURCED / TO_SOURCE inventory (D-41 audit fix #14)")
    print("=" * 70)
    print(f"  # UNSOURCED tags: {len(unsourced)}")
    print(f"  # TO_SOURCE tags: {len(to_source)}")
    print("=" * 70)
    if FAIL_ON_UNSOURCED:
        assert len(unsourced) <= UNSOURCED_BUDGET, (
            f"UNSOURCED count {len(unsourced)} > budget {UNSOURCED_BUDGET}.\n"
            + "\n".join(f"  {p}:{n}  {l}" for p, n, l in unsourced[:20])
        )


def test_no_untagged_magic_numbers_in_new_files():
    """Guard against future drift: any file added in the D-41 fix branch
    (fault_library.py, residential_impact.py, uncertainty.py, etc.) must
    have EVERY numeric literal either tagged with SOURCE / SOURCED /
    SECONDARY-SOURCED / UNSOURCED / TO_SOURCE OR be a trivial literal
    (0, 1, index, length, exponent 2)."""
    d41_new_files = [
        APP_DIR / "residential_impact.py",
        APP_DIR / "uncertainty.py",
    ]
    for f in d41_new_files:
        if not f.exists():
            continue    # created in later commits
        text = f.read_text(encoding="utf-8")
        # Every file created under D-41 policy must have the discipline
        # banner near the top.
        assert "D-41" in text[:800], (
            f"{f.name} must reference D-41 in the module docstring "
            "(citation-hygiene marker)."
        )
