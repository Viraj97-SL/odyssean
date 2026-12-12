"""FR-8 (AC-8), C31: deterministic pattern redaction with typed placeholders and a local map.

Real-model detectors (GLiNER, Presidio) are covered by C32 and the `slow` tests; this file needs
no extra and no network.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from odyssean.privacy.patterns import PATTERN_TYPES, detect_patterns
from odyssean.privacy.placeholders import apply_placeholders

PII_FILE = Path(__file__).resolve().parents[3] / "docs" / "evals" / "pii" / "pii.jsonl"


@pytest.fixture(scope="module")
def docs() -> list[dict[str, Any]]:
    lines = PII_FILE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def test_planted_patterns_removed(docs: list[dict[str, Any]]) -> None:
    """AC-8: every planted pattern-type entity in the PII set is gone from the output."""
    checked = 0
    for doc in docs:
        spans = detect_patterns(doc["text"])
        result = apply_placeholders(doc["text"], spans)
        for entity in doc["entities"]:
            if entity["type"] in PATTERN_TYPES:
                assert entity["text"] not in result.text, (doc["doc_id"], entity["text"])
                checked += 1
    assert checked > 60


def test_traps_are_not_redacted(docs: list[dict[str, Any]]) -> None:
    """FR-8: "Spark", "Jordan", version numbers and record counts survive."""
    for doc in docs:
        result = apply_placeholders(doc["text"], detect_patterns(doc["text"]))
        for trap in doc["traps"]:
            assert trap["text"] in result.text, (doc["doc_id"], trap["text"])


def test_placeholders_are_typed_and_map_is_local() -> None:
    text = "Mail a.b@example.com or a.b@example.com, NI QQ 12 34 56 A, SW1A 1AA."
    result = apply_placeholders(text, detect_patterns(text))
    assert "[EMAIL_1]" in result.text
    assert result.text.count("[EMAIL_1]") == 2  # the same value keeps one placeholder
    assert "[NI_NUMBER_1]" in result.text
    assert "[POSTCODE_1]" in result.text
    assert result.mapping["[EMAIL_1]"] == "a.b@example.com"
    assert "a.b@example.com" not in result.text


def test_overlapping_spans_are_merged() -> None:
    text = "see https://www.linkedin.com/in/someone-else and x"
    result = apply_placeholders(text, detect_patterns(text))
    assert "linkedin" not in result.text
    assert result.text.endswith("and x")


@given(st.text(max_size=300))
def test_never_raises_and_is_idempotent(text: str) -> None:
    once = apply_placeholders(text, detect_patterns(text))
    twice = apply_placeholders(once.text, detect_patterns(once.text))
    assert twice.text == once.text
