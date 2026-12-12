"""CV intake: validate a file before any parser sees it, then keep an owner-only copy (FR-1).

Validation order is cheapest first: extension, size, magic bytes (and the DOCX container), then
the PDF page count through pypdfium2, which reads the page tree without parsing text. Each reason
has its own error type. The stored copy is named by content hash, never by the original filename
(which usually carries the candidate's name), and sits in the owner-only `cv/files/` directory.
This module and `profile_store` are the only writers of the CV store (see the C03 allowlist).
"""

from __future__ import annotations

import hashlib
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Final

from sqlalchemy import Engine, insert, select

from odyssean.config.settings import CVSettings, Settings
from odyssean.cv.active_content import screen_active_content
from odyssean.domain.errors import (
    ConfigurationError,
    CVActiveContent,
    CVBadMagic,
    CVTooLarge,
    CVTooManyPages,
    CVUnsupportedType,
)
from odyssean.storage.cv_store import cv_store_path, restrict_to_owner
from odyssean.storage.cv_tables import cv_file

SUPPORTED_EXTENSIONS: Final = frozenset({".pdf", ".docx"})
CV_FILES_DIRNAME: Final = "files"
_PDF_MAGIC: Final = b"%PDF-"
_ZIP_MAGIC: Final = b"PK\x03\x04"
_DOCX_BODY: Final = "word/document.xml"
_HASH_PREFIX_LEN: Final = 16


@dataclass(frozen=True)
class ValidatedCV:
    extension: str
    size_bytes: int
    page_count: int | None  # None for DOCX: a page count needs layout, which we do not run
    content_hash: str


@dataclass(frozen=True)
class CVRecord:
    cv_id: str
    content_hash: str
    extension: str
    page_count: int | None
    stored_path: str


def _check_docx(data: bytes) -> None:
    if not data.startswith(_ZIP_MAGIC):
        raise CVBadMagic("the file is not a DOCX container")
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            if _DOCX_BODY not in archive.namelist():
                raise CVBadMagic("the DOCX container has no document body")
    except zipfile.BadZipFile as exc:
        raise CVBadMagic("the DOCX container is unreadable") from exc


def _refuse_active_content(data: bytes, extension: str) -> None:
    findings = screen_active_content(data, extension)
    if findings:
        raise CVActiveContent("; ".join(finding.message for finding in findings))


def _pdf_page_count(data: bytes) -> int:
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise ConfigurationError("PDF validation needs the `cv` extra (pypdfium2)") from exc
    try:
        document = pdfium.PdfDocument(data)
        try:
            return len(document)
        finally:
            document.close()
    except pdfium.PdfiumError as exc:
        raise CVBadMagic("the PDF is unreadable") from exc


def check_size(size: int, limits: CVSettings) -> None:
    """Refuse a file over the byte limit (shared with the UI upload path, C74)."""
    if size > limits.max_bytes:
        raise CVTooLarge(f"the file is larger than {limits.max_bytes // (1024 * 1024)} MB")


def validate_cv(data: bytes, filename: str, limits: CVSettings) -> ValidatedCV:
    """Check type, size, magic bytes and page count; raise a typed `CVValidationError`."""
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise CVUnsupportedType("only .pdf and .docx files are accepted")
    check_size(len(data), limits)
    pages: int | None = None
    if extension == ".pdf":
        if not data.startswith(_PDF_MAGIC):
            raise CVBadMagic("the file is not a PDF")
        _refuse_active_content(data, extension)
        pages = _pdf_page_count(data)
        if pages > limits.max_pages:
            raise CVTooManyPages(f"the PDF has more than {limits.max_pages} pages")
    else:
        _check_docx(data)
        _refuse_active_content(data, extension)
    return ValidatedCV(extension, len(data), pages, hashlib.sha256(data).hexdigest())


def _read_bounded(source: Path, limits: CVSettings) -> bytes:
    check_size(source.stat().st_size, limits)  # refuse before reading the whole file
    return source.read_bytes()


def _store_copy(settings: Settings, valid: ValidatedCV, data: bytes) -> Path:
    directory = cv_store_path(settings).parent / CV_FILES_DIRNAME
    directory.mkdir(parents=True, exist_ok=True)
    restrict_to_owner(directory)
    target = directory / f"{valid.content_hash}{valid.extension}"
    if not target.exists():
        target.write_bytes(data)
    restrict_to_owner(target)
    return target


def add_cv(engine: Engine, settings: Settings, source: Path) -> CVRecord:
    """Validate `source`, keep an owner-only copy and record it; adding the same bytes again
    returns the existing record."""
    data = _read_bounded(source, settings.cv)
    valid = validate_cv(data, source.name, settings.cv)
    with engine.begin() as conn:
        row = conn.execute(
            select(cv_file).where(cv_file.c.content_hash == valid.content_hash)
        ).first()
        if row is None:
            stored = _store_copy(settings, valid, data)
            cv_id = f"cv_{valid.content_hash[:_HASH_PREFIX_LEN]}"
            conn.execute(
                insert(cv_file).values(
                    cv_id=cv_id,
                    content_hash=valid.content_hash,
                    extension=valid.extension,
                    size_bytes=valid.size_bytes,
                    page_count=valid.page_count,
                    stored_path=str(stored),
                    created_at=datetime.now(UTC),
                )
            )
            return CVRecord(
                cv_id, valid.content_hash, valid.extension, valid.page_count, str(stored)
            )
    return CVRecord(row.cv_id, row.content_hash, row.extension, row.page_count, row.stored_path)
