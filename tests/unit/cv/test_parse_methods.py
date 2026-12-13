"""FR-2, C19, C21: PDF text comes from pdfplumber with a layout report; DOCX from python-docx.

Docling is the fallback for both and the method is recorded. PDF layout kinds are checked
against the five templates of the synthetic eval set."""

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from cvgen.generate import write_persona
from docx import Document
from hypothesis import given
from hypothesis import strategies as st

from odyssean.cv.extract_docx import ExtractedText, extract_docx, extract_docx_file
from odyssean.cv.extract_pdf import (
    LayoutReport,
    PdfplumberExtractor,
    PdfText,
    TextExtractor,
    Word,
    extract_pdf_file,
    layout_from_words,
)
from odyssean.cv.sandbox import run_sandboxed
from odyssean.domain.errors import CVParseError, DoclingUnavailable, NoExtractableText
from odyssean.metrics.personas import PERSONAS


def _docx_bytes(persona_index: int, tmp_path: Path) -> bytes:
    files = write_persona(PERSONAS[persona_index], tmp_path)
    return files.docx.read_bytes()


def _broken_docx() -> bytes:
    """A container with the right members but a document body that is not XML."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "this is not xml")
    return buffer.getvalue()


def _fake_docling(data: bytes) -> str:
    assert data  # it is handed the file bytes
    return "Fallback text from Docling"


def test_docx_python_docx_then_docling_on_failure(tmp_path: Path) -> None:
    """FR-2: a readable DOCX uses python-docx (Docling is not called); a deliberate failure
    falls back to Docling and says so; with no Docling the failure is visible and typed."""
    data = _docx_bytes(0, tmp_path)
    calls: list[bytes] = []

    def spy(payload: bytes) -> str:
        calls.append(payload)
        return "unused"

    first = extract_docx(data, docling=spy)
    assert first.method == "python-docx"
    assert PERSONAS[0].roles[0].employer in first.text
    assert calls == []

    fallback = extract_docx(_broken_docx(), docling=_fake_docling)
    assert fallback == ExtractedText("Fallback text from Docling", "docling")

    with pytest.raises(DoclingUnavailable):
        extract_docx(_broken_docx(), docling=None)


def test_empty_python_docx_result_also_falls_back() -> None:
    """A DOCX whose text lives where python-docx cannot see it (blank result) uses Docling."""
    buffer = io.BytesIO()
    Document().save(buffer)
    result = extract_docx(buffer.getvalue(), docling=_fake_docling)
    assert result.method == "docling"


def test_tables_are_read_in_document_order() -> None:
    document = Document()
    document.add_paragraph("Before")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "Left cell"
    table.rows[0].cells[1].text = "Right cell"
    document.add_paragraph("After")
    buffer = io.BytesIO()
    document.save(buffer)
    text = extract_docx(buffer.getvalue(), docling=None).text
    assert text.index("Before") < text.index("Left cell") < text.index("Right cell")
    assert text.index("Right cell") < text.index("After")


def test_extraction_runs_in_the_sandbox_and_records_the_method(tmp_path: Path) -> None:
    """NFR-2: the registered job reads the stored file in the child and returns text and method."""
    path = tmp_path / "stored.docx"
    path.write_bytes(_docx_bytes(1, tmp_path / "gen"))
    result = run_sandboxed("extract_docx", {"path": str(path)}, timeout_s=60)
    assert result["method"] == "python-docx"
    assert PERSONAS[1].roles[0].employer in result["text"]
    assert extract_docx_file(path, docling=None).method == "python-docx"


def test_sandbox_reports_missing_docling_without_text(tmp_path: Path) -> None:
    path = tmp_path / "broken.docx"
    path.write_bytes(_broken_docx())
    with pytest.raises(CVParseError) as info:
        run_sandboxed("extract_docx", {"path": str(path)}, timeout_s=60)
    assert "DoclingUnavailable" in str(info.value)


CV_DIR = Path(__file__).resolve().parents[3] / "docs" / "evals" / "cv_parse" / "cvs"
EXPECTED_LAYOUT = {
    "single_column": "single_column",
    "two_column": "two_column",
    "table": "table",
    "sidebar": "sidebar",
}


def _eval_pdf(template: str, n: int = 0) -> Path:
    return sorted(CV_DIR.glob(f"*.{template}.pdf"))[n]


def _truth(pdf: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(pdf.with_suffix(".truth.json").read_text(encoding="utf-8"))
    return loaded


def test_pdfplumber_for_single_column() -> None:
    """AC-2: a single-column CV is read by pdfplumber, in order, and routes to pdfplumber."""
    result = extract_pdf_file(_eval_pdf("single_column"))
    assert result.method == "pdfplumber"
    assert result.layout.kind == "single_column"
    assert result.layout.recommended_method == "pdfplumber"
    truth = _truth(_eval_pdf("single_column"))
    for role in truth["roles"]:
        assert role["employer"] in result.text
    assert "(cid:" not in result.text
    assert "\u2022" in result.text
    assert result.text.index("Experience") < result.text.index("Education")


def test_layout_kind_matches_template_across_the_eval_set() -> None:
    """FR-2: the heuristic classifies every synthetic text CV by its template (6 each)."""
    for template, expected in EXPECTED_LAYOUT.items():
        for path in sorted(CV_DIR.glob(f"*.{template}.pdf")):
            layout = extract_pdf_file(path).layout
            assert layout.kind == expected, path.name
            wants_docling = expected != "single_column"
            assert (layout.recommended_method == "docling") is wants_docling, path.name


def test_image_only_no_extractable_text() -> None:
    """AC-2: a scanned (image-only) PDF raises the typed error and never returns empty text."""
    for path in sorted(CV_DIR.glob("*.scanned.pdf"))[:2]:
        with pytest.raises(NoExtractableText):
            extract_pdf_file(path)


def test_sandbox_job_returns_text_method_and_layout() -> None:
    """NFR-2: the registered `extract_pdf` job runs in the child and reports the layout."""
    path = _eval_pdf("two_column")
    result = run_sandboxed("extract_pdf", {"path": str(path)}, timeout_s=60)
    assert result["method"] == "pdfplumber"
    assert result["layout"]["kind"] == "two_column"
    assert _truth(path)["roles"][0]["employer"] in result["text"]


def test_sandbox_reports_image_only_by_type(tmp_path: Path) -> None:
    with pytest.raises(CVParseError) as info:
        run_sandboxed("extract_pdf", {"path": str(_eval_pdf("scanned"))}, timeout_s=60)
    assert "NoExtractableText" in str(info.value)


class _StubDocling:
    """What C20's adapter will look like: same protocol, different method."""

    name = "docling"

    def extract(self, data: bytes) -> PdfText:
        layout = LayoutReport("two_column", 1, 100.0, 0, 1)
        return PdfText("stub text", "docling", layout)


def test_extractors_are_interchangeable_behind_the_protocol() -> None:
    extractors: list[TextExtractor] = [PdfplumberExtractor(), _StubDocling()]  # type: ignore[list-item]
    assert [e.name for e in extractors] == ["pdfplumber", "docling"]
    assert extract_pdf_file(_eval_pdf("single_column"), _StubDocling()).text == "stub text"  # type: ignore[arg-type]


def _page(*spans: tuple[float, float], repeat: int = 10) -> list[Word]:
    return [Word(a, b) for a, b in spans for _ in range(repeat)]


def test_layout_rules_on_word_boxes() -> None:
    one = [_page((50, 500))]
    two = [_page((50, 280), (320, 550))]
    side = [_page((20, 150), (190, 550))]
    assert layout_from_words(one, table_count=0, char_count=900).kind == "single_column"
    assert layout_from_words(two, table_count=0, char_count=900).kind == "two_column"
    assert layout_from_words(side, table_count=0, char_count=900).kind == "sidebar"
    assert layout_from_words(two, table_count=1, char_count=900).kind == "table"


def test_a_full_width_banner_does_not_hide_the_gutter() -> None:
    """One name line across both columns (1 word in 81) must not turn two columns into one."""
    words = [*_page((50, 280), (320, 550), repeat=40), Word(50, 550)]
    assert layout_from_words([words], table_count=0, char_count=900).kind == "two_column"


def test_chars_per_page_is_reported() -> None:
    assert layout_from_words([[], []], table_count=0, char_count=60).chars_per_page == 30


@given(
    st.lists(
        st.lists(
            st.tuples(st.floats(0, 600), st.floats(0, 600)).map(lambda t: Word(min(t), max(t))),
            max_size=30,
        ),
        max_size=3,
    )
)
def test_layout_never_raises_on_arbitrary_boxes(pages: list[list[Word]]) -> None:
    layout = layout_from_words(pages, table_count=0, char_count=0)
    assert layout.kind in {"single_column", "two_column", "sidebar"}
