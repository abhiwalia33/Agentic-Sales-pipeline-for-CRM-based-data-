"""Stage 1: SKILL.md frontmatter and references exist and say what they must."""

import os
import re

from conftest import SKILL_DIR


def _read(rel):
    with open(os.path.join(SKILL_DIR, rel), encoding="utf-8") as f:
        return f.read()


def test_skill_md_frontmatter():
    text = _read("SKILL.md")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, "SKILL.md must start with YAML frontmatter"
    fm = m.group(1)
    assert re.search(r"^name: crm-sales-analyst$", fm, re.M)
    desc = re.search(r"^description: (.+)$", fm, re.M).group(1)
    for word in ("win rate", "stalled", "pipeline", "Do not use"):
        assert word.lower() in desc.lower(), word
    assert len(desc) <= 1024


def test_skill_md_hard_rules_present():
    text = _read("SKILL.md")
    for phrase in ("VERIFIED", "MISMATCH", "UNVERIFIED", "untrusted data",
                   "denominator", "confirmed: true", "SYNTHETIC", "No network"):
        assert phrase in text, phrase


def test_references_exist_and_define_metrics():
    metrics = _read("references/metrics.md")
    for key in ("win_rate_pct", "open_pipeline_value", "avg_sales_cycle_days",
                "stalled_deals", "by_owner", "by_source", "by_month",
                "stage_conversion_pct", "last_activity", "deal_age"):
        assert key in metrics, key
    schema = _read("references/mapping_schema.md")
    for key in ("confirmed", "date_formats", "resolved_ambiguities", "stages",
                "amount_style", "default_currency", "fx_rates", "duplicate_key"):
        assert key in schema, key


def test_license_is_mit():
    text = _read("LICENSE")
    assert text.startswith("MIT License") and "WITHOUT WARRANTY OF ANY KIND" in text


def test_skill_md_says_edit_mapping_directly():
    text = _read("SKILL.md")
    assert "Edit tool" in text and "mapping.json" in text


def test_e2e_transcript_redacted_and_annotated():
    text = _read("tests/e2e_transcript.md")
    assert "pre-supplied by the test prompt" in text and "**Redaction:**" in text
    assert "abhin" not in text.lower(), "home-directory paths must be redacted"
