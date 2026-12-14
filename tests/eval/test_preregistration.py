"""FR-20, FR-21: EXP documents are pre-registered and their decision rule cannot move."""

import re
from pathlib import Path

import pytest

from odyssean.evals.prereg import extract_section

ROOT = Path(__file__).resolve().parents[2]
EXP_019 = ROOT / "docs" / "experiments" / "EXP-019.md"
TEMPLATE_SECTIONS = [
    "Question",
    "Hypothesis",
    "Baseline",
    "Candidates",
    "Dataset",
    "Metrics and decision rule",
    "Method",
    "Results",
    "Analysis",
    "Decision",
    "Follow-ups",
]
ARMS = ["BM25", "SBERT", "JobBERT-v2", "hybrid RRF", "reranker", "LLM judge"]


def test_exp019_sections_nonempty() -> None:
    """FR-20: EXP-019 states every pre-registration section, and no result, before any run."""
    text = EXP_019.read_text(encoding="utf-8")
    assert "| Status | Pre-registered (not run) |" in text
    for title in TEMPLATE_SECTIONS:
        assert extract_section(text, title), f"section {title!r} is empty"
    candidates = extract_section(text, "Candidates")
    for arm in ARMS:
        assert arm in candidates, f"arm {arm!r} missing from Candidates"
    rule = extract_section(text, "Metrics and decision rule")
    for needle in (
        "nDCG@10",
        "paired bootstrap",
        "excludes zero",
        "resamples",
        "seed",
        "p50",
        "p95",
        "per 1,000 queries",
        "minimum detectable difference",
        "best deterministic arm",
        "default unchanged",
        "negative results",
    ):
        assert needle.lower() in rule.lower(), f"decision rule lacks {needle!r}"
    assert "not yet labelled" in extract_section(text, "Dataset").lower()


def test_results_sections_hold_no_numbers_before_a_run() -> None:
    """FR-20: Results, Analysis and Decision are placeholders while the status says not run."""
    text = EXP_019.read_text(encoding="utf-8")
    for title in ("Results", "Analysis", "Decision"):
        body = extract_section(text, title)
        assert "not run" in body.lower()
        assert not re.search(r"\d", re.sub(r"[A-Z]+-\d+", "", body)), title


def test_extract_section_rejects_unknown_title() -> None:
    """FR-20: asking for a section that is not there is an error, never an empty string."""
    from odyssean.evals.prereg import PreregistrationError

    with pytest.raises(PreregistrationError):
        extract_section("# T\n\n## Question\nx\n", "Nope")
