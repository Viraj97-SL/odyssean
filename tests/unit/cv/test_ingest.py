"""FR-1 (AC-1), C15: CV validation limits, typed errors, and the owner-only stored copy."""

import io
import zipfile
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas
from sqlalchemy import select

from atalanta.config.settings import Settings
from atalanta.cv.ingest import SUPPORTED_EXTENSIONS, add_cv, validate_cv
from atalanta.domain.errors import (
    CVBadMagic,
    CVTooLarge,
    CVTooManyPages,
    CVUnsupportedType,
)
from atalanta.storage.cv_store import ensure_cv_store, is_owner_only, migrate_cv_store
from atalanta.storage.cv_tables import cv_file

MB = 1024 * 1024


def make_pdf(pages: int) -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, invariant=1)
    for number in range(pages):
        pdf.drawString(72, 720, f"Synthetic page {number + 1}")
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def make_docx_like() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<w:document/>")
    return buffer.getvalue()


def settings_for(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path / "data")


def test_validation_limits() -> None:
    """AC-1: 12 MB, 12 pages, bad magic and unsupported type are refused with distinct errors;
    a valid 2-page PDF passes."""
    settings = Settings(_env_file=None)
    limits = settings.cv
    big = b"%PDF-1.7\n" + b"0" * (12 * MB)
    with pytest.raises(CVTooLarge):
        validate_cv(big, "cv.pdf", limits)
    with pytest.raises(CVTooManyPages):
        validate_cv(make_pdf(12), "cv.pdf", limits)
    with pytest.raises(CVBadMagic):
        validate_cv(b"not a pdf at all", "cv.pdf", limits)
    with pytest.raises(CVBadMagic):
        validate_cv(make_pdf(1), "cv.docx", limits)
    with pytest.raises(CVUnsupportedType):
        validate_cv(make_pdf(1), "cv.exe", limits)
    ok = validate_cv(make_pdf(2), "CV.PDF", limits)
    assert (ok.extension, ok.page_count) == (".pdf", 2)
    assert len(ok.content_hash) == 64


def test_docx_container_checked_and_pages_unknown() -> None:
    limits = Settings(_env_file=None).cv
    assert validate_cv(make_docx_like(), "cv.docx", limits).page_count is None
    zip_only = io.BytesIO()
    with zipfile.ZipFile(zip_only, "w") as archive:
        archive.writestr("other.txt", "x")
    with pytest.raises(CVBadMagic):
        validate_cv(zip_only.getvalue(), "cv.docx", limits)
    assert frozenset({".pdf", ".docx"}) == SUPPORTED_EXTENSIONS


def test_corrupt_pdf_body_is_bad_magic_not_a_crash() -> None:
    limits = Settings(_env_file=None).cv
    with pytest.raises(CVBadMagic):
        validate_cv(b"%PDF-1.7\ngarbage without structure", "cv.pdf", limits)


def test_add_cv_stores_owner_only_copy_and_is_idempotent(tmp_path: Path) -> None:
    """FR-1, FR-38: the stored copy is owner-only, named by content hash (not by the original
    filename), recorded in the CV store, and adding it twice yields one record."""
    settings = settings_for(tmp_path)
    engine = ensure_cv_store(settings)
    migrate_cv_store(engine, settings)
    source = tmp_path / "Jane Synthetic Resume.pdf"
    source.write_bytes(make_pdf(2))

    first = add_cv(engine, settings, source)
    second = add_cv(engine, settings, source)

    assert first.cv_id == second.cv_id
    stored = Path(first.stored_path)
    assert stored.is_file()
    assert "Synthetic" not in stored.name
    assert stored.read_bytes() == source.read_bytes()
    assert is_owner_only(stored)
    assert is_owner_only(stored.parent)
    with engine.connect() as conn:
        rows = conn.execute(select(cv_file)).all()
    assert len(rows) == 1
    assert rows[0].page_count == 2
    engine.dispose()


def test_add_cv_refuses_oversized_file_before_reading_it(tmp_path: Path) -> None:
    settings = settings_for(tmp_path)
    engine = ensure_cv_store(settings)
    migrate_cv_store(engine, settings)
    source = tmp_path / "big.pdf"
    source.write_bytes(b"%PDF-1.7\n" + b"0" * (6 * MB))
    with pytest.raises(CVTooLarge):
        add_cv(engine, settings, source)
    assert not (settings.data_dir / "cv" / "files").exists() or not any(
        (settings.data_dir / "cv" / "files").iterdir()
    )
    engine.dispose()
