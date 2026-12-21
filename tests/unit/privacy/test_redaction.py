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
from odyssean.privacy.redaction import Redactor
from odyssean.privacy.spans import EntityLabel, PiiSpan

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


# --- C34: the pipeline (detector merge, allowlist, referee block, RedactedText) -----------------


class _NerStub:
    """Flags fixed words as the given label, like a model that over-fires on tech words."""

    name = "ner-stub"

    def __init__(self, hits: dict[str, EntityLabel]) -> None:
        self._hits = hits

    def detect(self, text: str) -> list[PiiSpan]:
        spans: list[PiiSpan] = []
        for word, label in self._hits.items():
            at = text.find(word)
            while at >= 0:
                spans.append(PiiSpan(start=at, end=at + len(word), label=label))
                at = text.find(word, at + 1)
        return spans


def test_allowlist_keeps_skill_spark_but_redacts_person() -> None:
    text = "Ada Placeholder built pipelines on Apache Spark at Northwind Traders."
    detector = _NerStub({"Ada Placeholder": "person_name", "Spark": "person_name"})
    result = Redactor([detector]).redact(text, protected_terms=["Northwind Traders"])
    assert "Ada Placeholder" not in result.text
    assert "Apache Spark" in result.text
    assert "Northwind Traders" in result.text


def test_employer_flagged_as_person_is_kept_but_unknown_name_is_not() -> None:
    text = "Rowan Thistle, Fabrikam Holdings"
    detector = _NerStub({"Rowan Thistle": "person_name", "Fabrikam Holdings": "person_name"})
    result = Redactor([detector]).redact(text, protected_terms=["Fabrikam Holdings"])
    assert result.text.startswith("[PERSON_NAME_1]")
    assert result.text.endswith("Fabrikam Holdings")


def test_organisations_are_not_redacted_and_pattern_spans_beat_the_allowlist() -> None:
    text = "Northwind Traders, contact spark@example.com"
    detector = _NerStub({"Northwind Traders": "organisation"})
    result = Redactor([detector]).redact(text, protected_terms=["spark"])
    assert "Northwind Traders" in result.text
    assert "spark@example.com" not in result.text


def test_referee_section_is_removed_whole(docs: list[dict[str, Any]]) -> None:
    protected = [d for d in docs if d["style"] == "protected"]
    assert protected
    for doc in protected:
        result = Redactor([]).redact(doc["text"])
        referees = [e for e in doc["entities"] if e["block"] == "referee"]
        assert referees
        for entity in referees:
            assert entity["text"] not in result.text
        assert result.counts["referee_block"] == 1


def test_redacted_text_repr_hides_values_and_records_detectors() -> None:
    result = Redactor([_NerStub({})]).redact("mail a@example.com")
    assert "a@example.com" not in repr(result)
    assert "ner-stub" in result.redactor_version


class _AddressStub:
    """Marks a fixed street phrase as an address, the way a model that misses the number would."""

    name = "address-stub"

    def __init__(self, phrase: str) -> None:
        self._phrase = phrase

    def detect(self, text: str) -> list[PiiSpan]:
        start = text.find(self._phrase)
        if start < 0:
            return []
        return [PiiSpan(start=start, end=start + len(self._phrase), label="address")]


@pytest.mark.parametrize("number", ["14", "14B", "27/A", "3-5", "Flat 2, 14"])
def test_house_number_before_a_model_address_is_redacted_with_it(number: str) -> None:
    """C32: a model address span that starts at the street name also takes the house number in
    front of it, so the number does not survive as an identifying fragment."""
    text = f"Contact\n{number}, Harbour Lane, Leeds\nSkills: Python"
    redacted = Redactor(detectors=[_AddressStub("Harbour Lane")]).redact(text)
    assert "14" not in redacted.text
    assert "Harbour Lane" not in redacted.text
    assert "Skills: Python" in redacted.text


def test_a_number_that_is_not_next_to_the_address_is_kept() -> None:
    """Only a number directly in front of the address span is taken; other numbers stay."""
    text = "Led a team of 14 engineers.\nHarbour Lane, Leeds"
    redacted = Redactor(detectors=[_AddressStub("Harbour Lane")]).redact(text)
    assert "team of 14 engineers" in redacted.text
