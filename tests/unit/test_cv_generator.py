"""FR-34, NFR-8, D4, C07: synthetic CV generator (PDF, DOCX, ground truth, planted PII)."""

import json
from pathlib import Path

import pdfplumber
import pytest
from cvgen.generate import PersonaFiles, write_persona
from docx import Document

from odyssean.metrics.personas import (
    PERSONAS,
    Canary,
    PersonaSpec,
    canaries,
    ground_truth,
    is_synthetic,
)


def _squash(text: str) -> str:
    """Whitespace-free text, so line wrapping and hyphen breaks do not matter."""
    return "".join(text.split())


def _pdf_text(path: Path) -> str:
    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def _docx_text(path: Path) -> str:
    return "\n".join(p.text for p in Document(str(path)).paragraphs)


def _strings(persona: PersonaSpec) -> list[str]:
    truth = ground_truth(persona)
    found = [truth["summary"], *truth["skills"]]
    for role in truth["roles"]:
        found += [role["employer"], role["title"], *role["bullets"]]
    for entry in truth["education"]:
        found += [entry["institution"], entry["degree"]]
    return [str(s) for s in found]


@pytest.fixture(scope="module", params=PERSONAS, ids=lambda p: p.persona_id)
def rendered(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> tuple[PersonaSpec, PersonaFiles]:
    persona: PersonaSpec = request.param
    return persona, write_persona(persona, tmp_path_factory.mktemp(persona.persona_id))


def test_ground_truth_matches_rendered_text(rendered: tuple[PersonaSpec, PersonaFiles]) -> None:
    """FR-34: every ground-truth string appears in the PDF text and in the DOCX text."""
    persona, files = rendered
    for text in (_pdf_text(files.pdf), _docx_text(files.docx)):
        squashed = _squash(text)
        missing = [s for s in _strings(persona) if _squash(s) not in squashed]
        assert missing == []


def test_canaries_present_and_synthetic(rendered: tuple[PersonaSpec, PersonaFiles]) -> None:
    """NFR-8: every planted identifier is rendered, and lies in a range reserved for fiction."""
    persona, files = rendered
    pdf, docx = _squash(_pdf_text(files.pdf)), _squash(_docx_text(files.docx))
    assert {c.kind for c in canaries(persona)} >= {
        "name", "email", "phone", "postcode", "ni_number", "address", "linkedin"
    }  # fmt: skip
    for canary in canaries(persona):
        assert is_synthetic(canary), canary.kind
        assert _squash(canary.value) in pdf, canary.kind
        assert _squash(canary.value) in docx, canary.kind


def test_non_synthetic_values_are_rejected() -> None:
    """The synthetic check refuses real-looking identifiers."""
    for bad in (
        Canary("email", "someone@gmail.com"),
        Canary("phone", "07912 345678"),
        Canary("postcode", "SW1A 1AA"),
        Canary("ni_number", "AB 12 34 56 C"),
        Canary("linkedin", "https://www.linkedin.com/in/real-person"),
        Canary("unknown", "x"),
    ):
        assert not is_synthetic(bad)


def test_ground_truth_json_written_and_flagged_synthetic(
    rendered: tuple[PersonaSpec, PersonaFiles],
) -> None:
    persona, files = rendered
    data = json.loads(files.truth.read_text(encoding="utf-8"))
    assert data == json.loads(json.dumps(ground_truth(persona)))
    assert data["synthetic"] is True


def test_rendering_is_deterministic(tmp_path: Path) -> None:
    """Committed fixtures must be reproducible byte for byte."""
    persona = PERSONAS[0]
    first = write_persona(persona, tmp_path / "a")
    second = write_persona(persona, tmp_path / "b")
    assert first.pdf.read_bytes() == second.pdf.read_bytes()
    assert first.truth.read_bytes() == second.truth.read_bytes()
    assert _docx_text(first.docx) == _docx_text(second.docx)


def test_personas_are_distinct_and_cover_three_roles() -> None:
    assert len({p.persona_id for p in PERSONAS}) == len(PERSONAS) == 3
    assert len({p.name for p in PERSONAS}) == 3
    assert len({p.target_role_key for p in PERSONAS}) == 3
