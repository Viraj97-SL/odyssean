"""FR-2, C21: DOCX text comes from python-docx; Docling is the fallback; the method is recorded."""

import io
import zipfile
from pathlib import Path

import pytest
from cvgen.generate import write_persona
from docx import Document

from odyssean.cv.extract_docx import ExtractedText, extract_docx, extract_docx_file
from odyssean.cv.sandbox import run_sandboxed
from odyssean.domain.errors import CVParseError, DoclingUnavailable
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
