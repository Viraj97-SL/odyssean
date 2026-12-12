"""FR-34, FR-8, C12: the PII evaluation set under docs/evals/pii has exact, verifiable spans.

Each document is CV text generated from a persona; every planted identifier is an entity with
character offsets, and ambiguous words and numbers that are NOT personal data are listed as traps.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from cvgen.pii_set import ENTITY_TYPES, check_pii_set

from atalanta.metrics.golden import scan_directory
from atalanta.metrics.personas import Canary, is_synthetic
from atalanta.pii.strip import strip_pii

PII_DIR = Path(__file__).resolve().parents[2] / "docs" / "evals" / "pii"
CANARY_KIND = {"person_name": "name", "url": "linkedin"}
TRAP_WORDS = {"Spark", "Jordan", "Julia", "Ray"}


@pytest.fixture(scope="module")
def docs() -> list[dict[str, Any]]:
    path = PII_DIR / "pii.jsonl"
    assert path.is_file(), "docs/evals/pii/pii.jsonl is missing"
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def test_entity_spans_match_the_text(docs: list[dict[str, Any]]) -> None:
    for doc in docs:
        previous_end = 0
        for entity in sorted(doc["entities"], key=lambda e: e["start"]):
            assert doc["text"][entity["start"] : entity["end"]] == entity["text"], doc["doc_id"]
            assert entity["start"] >= previous_end, f"overlap in {doc['doc_id']}"
            assert entity["type"] in ENTITY_TYPES
            previous_end = entity["end"]


def test_traps_match_the_text_and_never_overlap_entities(docs: list[dict[str, Any]]) -> None:
    for doc in docs:
        for trap in doc["traps"]:
            assert doc["text"][trap["start"] : trap["end"]] == trap["text"], doc["doc_id"]
            for entity in doc["entities"]:
                assert trap["end"] <= entity["start"] or entity["end"] <= trap["start"]


def test_false_positive_traps_and_referee_blocks_are_present(docs: list[dict[str, Any]]) -> None:
    trap_words = {t["text"] for d in docs for t in d["traps"]}
    assert trap_words >= TRAP_WORDS
    assert any(t["kind"] == "number" for d in docs for t in d["traps"])
    referee_types = {e["type"] for d in docs for e in d["entities"] if e["block"] == "referee"}
    assert {"person_name", "email", "phone"} <= referee_types
    assert any(not d["entities"] for d in docs), "a trap-only document is required"


def test_every_entity_type_is_covered_with_synthetic_values(docs: list[dict[str, Any]]) -> None:
    """NFR-8: identifiers sit in fiction-reserved ranges (CANARY_RULES)."""
    seen: set[str] = set()
    for doc in docs:
        for entity in doc["entities"]:
            seen.add(entity["type"])
            kind = CANARY_KIND.get(entity["type"], entity["type"])
            if kind in {"person_name", "date_of_birth"}:
                continue  # dates of birth are invented in `cvgen.protected`
            assert is_synthetic(Canary(kind, entity["text"])), (doc["doc_id"], entity["type"])
    assert seen == set(ENTITY_TYPES)


def test_persona_canaries_are_all_annotated(docs: list[dict[str, Any]]) -> None:
    for doc in docs:
        for canary in doc["canaries"]:
            kind = {"name": "person_name", "linkedin": "url"}.get(canary["type"], canary["type"])
            spans = [
                e for e in doc["entities"] if e["type"] == kind and e["text"] == canary["value"]
            ]
            assert spans, (doc["doc_id"], canary["type"])
            assert doc["text"].count(canary["value"]) == len(spans)


def test_a_deterministic_baseline_finds_every_email(docs: list[dict[str, Any]]) -> None:
    """The set is usable: strip A removes each annotated email, so offsets point at real emails."""
    for doc in docs:
        stripped = strip_pii(doc["text"]).text
        for entity in doc["entities"]:
            if entity["type"] == "email":
                assert entity["text"] not in stripped


def test_set_hygiene_and_generator_agree() -> None:
    assert scan_directory(PII_DIR) == []
    assert check_pii_set(PII_DIR) == []
