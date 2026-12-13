"""CV actions: add, show, edit, delete and redaction preview (FR-1, FR-6, FR-7, FR-9, C69).

`add_cv_file` validates and stores the file, extracts its text in the sandbox, parses it
deterministically and saves the profile. Text is never logged or returned except by `show`
(the profile) and `redact_preview` (redacted text), both for the local owner.
"""

from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Engine, select

from odyssean.config.settings import Settings
from odyssean.cv.delete import DeleteReport, delete_cv, verify_cv_deleted
from odyssean.cv.hooks import CvHooks, use_hooks
from odyssean.cv.ingest import CVRecord, add_cv
from odyssean.cv.llm_extract import propose_fields
from odyssean.cv.parse import parse_cv_text
from odyssean.cv.profile_store import (
    load_profile,
    remove_education,
    remove_role,
    save_parsed_profile,
)
from odyssean.cv.sandbox import run_sandboxed
from odyssean.domain.errors import NoExtractableText, OdysseanError, ProfileNotFound
from odyssean.llm.sync import run_sync
from odyssean.privacy.gate import RedactionGate, find_residuals
from odyssean.privacy.log_guard import guard_profile_in_logs
from odyssean.privacy.redaction import RedactedText, Redactor
from odyssean.profile.models import CandidateProfile
from odyssean.services import llm as llm_service
from odyssean.services.store import cv_engine, resolve_cv_id
from odyssean.storage.cv_tables import cv_file

logger = logging.getLogger("odyssean.cv")
_JOBS: Final = {".pdf": "extract_pdf", ".docx": "extract_docx"}


@dataclass(frozen=True)
class AddResult:
    """A stored and parsed CV; `profile.parse_report` is what the user is shown."""

    cv_id: str
    profile: CandidateProfile
    llm_status: str | None = None  # None: the LLM field proposer was not asked for
    llm_reason: str | None = None  # why it was skipped or degraded


@dataclass(frozen=True)
class DeleteOutcome:
    report: DeleteReport
    remaining: list[str] | None  # None unless verification was requested


@dataclass(frozen=True)
class RedactPreview:
    """Redacted CV text and the kinds of the user's identifiers still in it (never values)."""

    text: str
    counts: dict[str, int]
    residual_kinds: tuple[str, ...]
    model_detector: bool


def _extract_text(settings: Settings, record: CVRecord) -> tuple[str, str]:
    """Run the extractor in the sandbox; return (text, method)."""
    job = _JOBS[record.extension]
    result: dict[str, Any] = run_sandboxed(
        job,
        {"path": record.stored_path},
        timeout_s=settings.cv.parse_timeout_s,
        memory_mb=settings.cv.parse_memory_mb,
    )
    text = str(result.get("text", ""))
    if not text.strip():
        raise NoExtractableText("no text could be extracted from the file")
    return text, str(result.get("method", job))


def _ml_hooks(settings: Settings, record: CVRecord, text: str, method: str) -> CvHooks | None:
    """The opt-in line-classifier hooks (EXP-018), or None: off by default, PDFs only, and any
    failure of the optional model leaves the rules alone."""
    if not settings.features.cv_ml_hooks or method != "pdfplumber":
        return None
    from odyssean.cv.ml.loader import hooks_from_probs  # `cv-ml-lite` extra: import lazily

    try:
        result: dict[str, Any] = run_sandboxed(
            "ml_line_probs",
            {"path": record.stored_path, "text": text},
            timeout_s=settings.cv.parse_timeout_s,
            memory_mb=settings.cv.parse_memory_mb,
        )
        return hooks_from_probs(text, result["probs"])
    except (OdysseanError, ValueError, KeyError, ImportError) as exc:
        logger.warning("cv_ml_hooks skipped: %s", type(exc).__name__)
        return None


def _record_of(engine: Engine, cv_id: str) -> CVRecord:
    with engine.connect() as conn:
        row = conn.execute(select(cv_file).where(cv_file.c.cv_id == cv_id)).first()
    if row is None:
        raise ProfileNotFound("no such CV is stored")
    return CVRecord(row.cv_id, row.content_hash, row.extension, row.page_count, row.stored_path)


def _propose(
    settings: Settings,
    engine: Engine,
    parsed: CandidateProfile,
    text: str,
    access: llm_service.LLMAccess,
    gate: RedactionGate | None,
) -> tuple[CandidateProfile, str, str | None]:
    """Run the optional field proposer (C40); the deterministic profile survives any failure."""
    client = llm_service.build_client(settings, engine, parsed, access, gate=gate)
    outcome = run_sync(lambda: propose_fields(parsed, text, client))
    return outcome.profile, outcome.status, outcome.reason


def add_cv_file(
    settings: Settings,
    source: Path,
    *,
    confirm_overwrite: bool = False,
    llm_access: llm_service.LLMAccess | None = None,
    gate: RedactionGate | None = None,
) -> AddResult:
    """Store `source`, parse it and save the profile.

    With `llm_access` and `cv.llm_extraction_enabled` the LLM field proposer adds verified
    fields (C40); consent is checked first, so a refusal raises `ConsentRefusedError` before
    anything is stored.

    Raises a `CVValidationError` subtype for a refused file, `CVParseError` for an extraction
    failure and `ProfileEditConflict` if the stored profile has user edits and the caller has not
    confirmed the overwrite.
    """
    access = llm_access if settings.cv.llm_extraction_enabled else None
    with cv_engine(settings) as engine:
        if access is not None:
            llm_service.require_consent(settings, engine, access)
        record = add_cv(engine, settings, source)
        text, method = _extract_text(settings, record)
        with use_hooks(_ml_hooks(settings, record, text, method)):
            parsed = parse_cv_text(
                text,
                source_file_hash=record.content_hash,
                parse_method=method,
                page_count=record.page_count,
            )
        status, reason = None, None
        if access is not None:
            parsed, status, reason = _propose(settings, engine, parsed, text, access, gate)
        stored = save_parsed_profile(
            engine, record.cv_id, parsed, confirm_overwrite=confirm_overwrite
        )
    guard_profile_in_logs(stored)
    return AddResult(record.cv_id, stored, status, reason)


def add_cv_bytes(
    settings: Settings, data: bytes, filename: str, *, confirm_overwrite: bool = False
) -> AddResult:
    """`add_cv_file` for an upload: the bytes are staged in a private temporary directory that
    keeps the original suffix (the type check reads it), then follow the same path as the CLI."""
    suffix = Path(filename).suffix.lower()
    with tempfile.TemporaryDirectory(prefix="odyssean-upload-") as staging:
        source = Path(staging) / f"upload{suffix}"
        source.write_bytes(data)
        return add_cv_file(settings, source, confirm_overwrite=confirm_overwrite)


def show_profile(settings: Settings, cv_id: str | None = None) -> tuple[str, CandidateProfile]:
    """The profile of `cv_id` (default: the latest CV)."""
    with cv_engine(settings) as engine:
        resolved = resolve_cv_id(engine, cv_id)
        stored = load_profile(engine, resolved)
    if stored is None:
        raise ProfileNotFound("no profile is stored for this CV")
    guard_profile_in_logs(stored)
    return resolved, stored


def edit_profile(
    settings: Settings,
    cv_id: str | None = None,
    *,
    remove_role_index: int | None = None,
    remove_education_index: int | None = None,
) -> CandidateProfile:
    """Remove a role or an education entry by its position in the stored profile."""
    with cv_engine(settings) as engine:
        resolved = resolve_cv_id(engine, cv_id)
        stored = load_profile(engine, resolved)
        if stored is None:
            raise ProfileNotFound("no profile is stored for this CV")
        if remove_role_index is not None:
            stored = remove_role(engine, resolved, remove_role_index)
        if remove_education_index is not None:
            stored = remove_education(engine, resolved, remove_education_index)
    return stored


def delete_cv_everywhere(
    settings: Settings, cv_id: str | None = None, *, verify: bool = False
) -> DeleteOutcome:
    """Delete the CV and everything derived from it; optionally list what remains."""
    with cv_engine(settings) as engine:
        resolved = resolve_cv_id(engine, cv_id)
        report = delete_cv(engine, settings, resolved)
        remaining = verify_cv_deleted(engine, settings, resolved) if verify else None
    return DeleteOutcome(report, remaining)


def load_cv_text(settings: Settings, cv_id: str | None = None) -> tuple[CandidateProfile, str]:
    """The stored profile of `cv_id` (default: the latest) and the CV text re-extracted locally."""
    with cv_engine(settings) as engine:
        resolved = resolve_cv_id(engine, cv_id)
        stored = load_profile(engine, resolved)
        if stored is None:
            raise ProfileNotFound("no profile is stored for this CV")
        text, _ = _extract_text(settings, _record_of(engine, resolved))
    return stored, text


def redact_preview(settings: Settings, cv_id: str | None = None) -> RedactPreview:
    """What redaction would send on: pattern pass only, fully local (no model is downloaded).

    Names are caught only when a name model is installed, so the residual scan reports any of
    the profile's own identifiers that are still present.
    """
    stored, text = load_cv_text(settings, cv_id)
    redactor = Redactor()
    redacted: RedactedText = redactor.redact(
        text, protected_terms=[r.employer for r in stored.roles]
    )
    residual = find_residuals(redacted.text, stored.identity)
    return RedactPreview(redacted.text, redacted.counts, residual, redactor.has_model_detector)
