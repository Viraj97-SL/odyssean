"""DOCX text extraction (FR-2, C21): python-docx first, Docling when it cannot read the file.

Text comes out in document order, with table cells joined by a tab and rows by a newline. The
method is returned so the profile can record it (`parse_method`). Docling lives in its own
environment (ADR-0007, C20); until that bridge exists `load_docling_fallback()` returns None, a
file python-docx cannot read raises `DoclingUnavailable`, and the caller shows it as a degraded
state instead of failing silently. This module runs inside the sandbox child (job `extract_docx`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Literal

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

from odyssean.domain.errors import DoclingUnavailable

DoclingFallback = Callable[[bytes], str]
Method = Literal["python-docx", "docling"]


@dataclass(frozen=True)
class ExtractedText:
    text: str
    method: Method


def _table_text(table: Table) -> str:
    rows = ("\t".join(cell.text for cell in row.cells) for row in table.rows)
    return "\n".join(rows)


def _python_docx_text(data: bytes) -> str:
    document = Document(BytesIO(data))
    parent: Any = document.element.body
    parts: list[str] = []
    for child in parent.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            parts.append(Paragraph(child, document).text)
        elif tag == "tbl":
            parts.append(_table_text(Table(child, document)))
    return "\n".join(parts)


def load_docling_fallback() -> DoclingFallback | None:
    """The Docling bridge, or None while its environment is not wired (C20)."""
    return None


def extract_docx(data: bytes, *, docling: DoclingFallback | None) -> ExtractedText:
    """Extract text with python-docx; use `docling` if that fails or finds no text."""
    try:
        text = _python_docx_text(data)
    except Exception:  # noqa: BLE001 - any reader failure means: try the fallback
        text = ""
    if text.strip():
        return ExtractedText(text, "python-docx")
    if docling is None:
        raise DoclingUnavailable("python-docx could not read the file and Docling is missing")
    return ExtractedText(docling(data), "docling")


def extract_docx_file(path: Path, *, docling: DoclingFallback | None) -> ExtractedText:
    return extract_docx(path.read_bytes(), docling=docling)


def extract_docx_job(payload: dict[str, Any]) -> dict[str, Any]:
    """Sandbox job: `{"path": ...}` in, `{"text", "method"}` out."""
    result = extract_docx_file(Path(payload["path"]), docling=load_docling_fallback())
    return {"text": result.text, "method": result.method}
