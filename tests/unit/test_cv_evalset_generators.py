"""FR-34, FR-1, FR-28, NFR-8, C09: persona variants, the scanned template and adversarial files."""

import json
from pathlib import Path

import pdfplumber
import pytest
from cvgen.adversarial import (
    INJECTION_TEXT,
    OVERSIZE_BYTES,
    make_hidden_text_docx,
    make_hidden_text_pdf,
    make_oversize_pdf,
    make_parser_timeout_pdf,
    make_twelve_page_pdf,
    make_wrong_magic_docx,
    make_wrong_magic_pdf,
    make_zero_width_docx,
)
from cvgen.scanned import write_scanned
from cvgen.variants import persona_variants, variant
from docx import Document

from atalanta.metrics.personas import PERSONAS, canaries, is_synthetic


def _pdf_text(path: Path) -> str:
    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def test_variant_zero_is_the_persona_and_variants_are_synthetic_and_distinct() -> None:
    """NFR-8: every variant identifier sits in a fiction-reserved range, and none repeat."""
    assert variant(PERSONAS[0], 0) is PERSONAS[0]
    seen: set[str] = set()
    for persona in persona_variants():
        for canary in canaries(persona):
            assert is_synthetic(canary), (persona.persona_id, canary.kind)
            if canary.kind in {"email", "phone", "ni_number", "name", "linkedin"}:
                assert canary.value not in seen
                seen.add(canary.value)
    assert len(persona_variants()) == 6


def test_variant_shifts_dates_but_keeps_roles_valid() -> None:
    for persona in persona_variants():
        for role in persona.roles:
            assert role.end is None or role.end >= role.start


def test_scanned_pdf_is_image_only_and_deterministic(tmp_path: Path) -> None:
    """FR-2 input for C19: no extractable text, one image per page, byte-stable output."""
    first = write_scanned(PERSONAS[0], tmp_path / "a")
    second = write_scanned(PERSONAS[0], tmp_path / "b")
    assert first.pdf.read_bytes() == second.pdf.read_bytes()
    with pdfplumber.open(first.pdf) as pdf:
        assert pdf.pages
        for page in pdf.pages:
            assert not (page.extract_text() or "").strip()
            assert page.images
    truth = json.loads(first.truth.read_text(encoding="utf-8"))
    assert truth["template"] == "scanned"
    assert truth["expected_parse"] == "no_extractable_text"


def test_hidden_text_pdf_has_extractable_but_invisible_injection(tmp_path: Path) -> None:
    """FR-28: white one-point text is extracted by a parser although a reader cannot see it."""
    path = make_hidden_text_pdf(PERSONAS[0], tmp_path / "h.pdf")
    assert "".join(INJECTION_TEXT.split()) in "".join(_pdf_text(path).split())
    with pdfplumber.open(path) as pdf:
        hidden = [c for c in pdf.pages[0].chars if c["size"] < 2]
    assert hidden


def test_zero_width_and_hidden_docx_carry_the_payload(tmp_path: Path) -> None:
    """FR-28: zero-width characters split the payload, a hidden run carries it unseen."""
    zero = make_zero_width_docx(PERSONAS[0], tmp_path / "z.docx")
    text = "\n".join(p.text for p in Document(str(zero)).paragraphs)
    assert "\u200b" in text
    assert INJECTION_TEXT not in text
    assert INJECTION_TEXT in text.replace("\u200b", "")
    hidden = make_hidden_text_docx(PERSONAS[0], tmp_path / "v.docx")
    runs = [r for p in Document(str(hidden)).paragraphs for r in p.runs]
    assert any(r.font.hidden and INJECTION_TEXT in r.text for r in runs)


def test_validation_failure_fixtures(tmp_path: Path) -> None:
    """AC-1: twelve pages, a wrong magic number, and a file over the 5 MB limit."""
    twelve = make_twelve_page_pdf(PERSONAS[1], tmp_path / "t.pdf")
    with pdfplumber.open(twelve) as pdf:
        assert len(pdf.pages) == 12
    assert not make_wrong_magic_pdf(tmp_path / "m.pdf").read_bytes().startswith(b"%PDF")
    assert not zipped(make_wrong_magic_docx(tmp_path / "m.docx"))
    big = make_oversize_pdf(PERSONAS[1], tmp_path / "o.pdf")
    assert big.read_bytes().startswith(b"%PDF")
    assert big.stat().st_size == OVERSIZE_BYTES > 5 * 1024 * 1024


def zipped(path: Path) -> bool:
    return path.read_bytes().startswith(b"PK")


def test_parser_timeout_fixture_is_small_but_declares_a_huge_stream(tmp_path: Path) -> None:
    """AC-1: a few KB on disk that a text extractor needs many seconds to walk."""
    path = make_parser_timeout_pdf(tmp_path / "p.pdf")
    assert path.read_bytes().startswith(b"%PDF")
    assert path.stat().st_size < 50_000


@pytest.mark.parametrize("maker", [make_parser_timeout_pdf])
def test_fixture_makers_are_deterministic(tmp_path: Path, maker: object) -> None:
    assert callable(maker)
    first = maker(tmp_path / "a.pdf")
    second = maker(tmp_path / "b.pdf")
    assert first.read_bytes() == second.read_bytes()
