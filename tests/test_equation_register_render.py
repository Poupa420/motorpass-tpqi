"""D-113 Block 4: behavioural tests for equation_register.render_markdown
and summary_table. Prior state: 237 + 54 + 31 uncovered mutants (rendering
formatters). Even though this is 'just formatting', it's the public
deliverable — silent formatting bugs corrupt the R9 audit surface.
"""
from __future__ import annotations

from collections import Counter

from app.equation_register import (
    Verification,
    as_json,
    render_markdown,
    summary_table,
    verify_all,
)


# ─────────────────────────────────────────────────────────────────────────────
# Real results — the register is small enough to test against every entry
# ─────────────────────────────────────────────────────────────────────────────
def _rs():
    return verify_all()


class TestSummaryTable:
    def test_returns_non_empty_string(self):
        t = summary_table(_rs())
        assert isinstance(t, str) and len(t) > 100

    def test_has_header_and_ruler(self):
        t = summary_table(_rs())
        assert "ID" in t and "DIM" in t and "LIM" in t and "IND" in t
        # Rulers are dashes
        assert "----" in t

    def test_one_line_per_equation(self):
        rs = _rs()
        t = summary_table(rs)
        lines = t.split("\n")
        # header + ruler + N eq lines + closing ruler + totals + citations
        # Each equation line contains its ID
        eq_ids = {r.id for r in rs}
        matched = sum(1 for line in lines if any(f"{eid} " in line for eid in eq_ids))
        assert matched == len(rs), (
            f"expected {len(rs)} equation lines, matched {matched}")

    def test_totals_line_present(self):
        rs = _rs()
        t = summary_table(rs)
        assert f"Total: {len(rs)}" in t

    def test_citation_breakdown_present(self):
        t = summary_table(_rs())
        assert "VERIFIED" in t
        assert "SECONDARY_SOURCE_ONLY" in t
        assert "UNSOURCED" in t


class TestRenderMarkdown:
    def test_returns_markdown_document(self):
        md = render_markdown(_rs())
        assert isinstance(md, str)
        assert md.startswith("# EQUATION_REGISTER")

    def test_contains_summary_section(self):
        md = render_markdown(_rs())
        assert "## Summary" in md
        assert "Total equations registered:" in md

    def test_contains_status_table_columns(self):
        md = render_markdown(_rs())
        for col in ("ID", "Dim", "Lim", "Indep", "Source", "Domain", "Name"):
            assert col in md

    def test_every_equation_id_appears(self):
        rs = _rs()
        md = render_markdown(rs)
        for r in rs:
            assert r.id in md, f"EQ id {r.id} missing from markdown"

    def test_citation_totals_match_counter(self):
        rs = _rs()
        c = Counter(r.source_level for r in rs)
        md = render_markdown(rs)
        # Look for each count being present
        for level, count in c.items():
            # Rendered as "**N**"
            assert f"**{count}**" in md, (
                f"{level} count {count} not in markdown")

    def test_regeneration_command_documented(self):
        md = render_markdown(_rs())
        assert "app.equation_register" in md

    def test_r9_reference_present(self):
        """The doc must cite R9 (three-way verification) — losing this
        reference means the audit trail is corrupted."""
        md = render_markdown(_rs())
        assert "R9" in md


class TestAsJson:
    def test_valid_json_string(self):
        import json
        js = as_json(_rs())
        # Must parse as JSON
        parsed = json.loads(js)
        assert isinstance(parsed, list)
        assert len(parsed) == len(_rs())

    def test_json_entries_have_required_fields(self):
        import json
        parsed = json.loads(as_json(_rs()))
        for entry in parsed:
            for k in ("id", "name", "source_level", "domain"):
                assert k in entry, f"missing key {k}"


class TestVerificationDataclass:
    def test_all_ok_true_when_three_pass(self):
        v = Verification(
            id="EQ-TEST", name="test", symbolic="",
            domain="test", file_line="test.py:1",
            source="test", source_level="VERIFIED", assumptions="")
        v.dim_ok = True; v.limit_ok = True; v.indep_ok = True
        assert v.all_ok is True

    def test_all_ok_false_when_dim_fails(self):
        v = Verification(
            id="EQ-TEST", name="test", symbolic="",
            domain="test", file_line="test.py:1",
            source="test", source_level="VERIFIED", assumptions="")
        v.dim_ok = False; v.limit_ok = True; v.indep_ok = True
        assert v.all_ok is False

    def test_all_ok_treats_none_dim_as_pass(self):
        """dim_ok=None ⇒ 'not-applicable' passes (per code)."""
        v = Verification(
            id="EQ-TEST", name="test", symbolic="",
            domain="test", file_line="test.py:1",
            source="test", source_level="VERIFIED", assumptions="")
        v.dim_ok = None; v.limit_ok = True; v.indep_ok = True
        assert v.all_ok is True
