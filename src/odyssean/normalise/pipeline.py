"""Normaliser orchestrator (FR-1, FR-2, FR-15, FR-16).

`normalise_posting` takes a raw posting exactly as a connector produced it. The first thing it
does is `strip_raw_posting`, so everything after it (and everything a caller writes) works on
PII-stripped data. It then cleans and parses fields and validates the result as a `Job`. A
posting that cannot become a valid `Job` yields one reason per defect and no job; the caller
writes those to the reject table. Enrichment fields (work model, role family, seniority, skills)
get neutral values here and are set later by the enrichment stage.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from pydantic import ValidationError

from odyssean.domain.job import Job, RoleFamily, SalarySource, Seniority, WorkModel
from odyssean.domain.raw import RawPosting
from odyssean.normalise.company import normalise_company
from odyssean.normalise.employment import parse_employment_type, parse_salary_period
from odyssean.normalise.language import detect_language
from odyssean.normalise.location import parse_location
from odyssean.normalise.text import clean_description
from odyssean.normalise.timestamps import parse_timestamp
from odyssean.normalise.urls import canonical_url
from odyssean.pii.posting import strip_raw_posting

NORMALISE_VERSION: Final = "normalise-1"
UNENRICHED_VERSION: Final = "unenriched"
_JOB_ID_HEX: Final = 24
_CURRENCY_LENGTH: Final = 3


class RejectReason(StrEnum):
    EMPTY_TITLE = "empty_title"
    MISSING_COMPANY = "missing_company"
    UNPARSEABLE_DATE = "unparseable_date"
    MISSING_SOURCE_URL = "missing_source_url"
    INVALID_SOURCE_URL = "invalid_source_url"
    SCHEMA_INVALID = "schema_invalid"  # stored as "schema_invalid: <field names>"


@dataclass(frozen=True)
class NormalisedPosting:
    """The outcome for one posting: a job or reasons, plus the stripped posting and its counts."""

    posting: RawPosting  # PII-stripped; this is what may be stored
    job: Job | None
    reasons: tuple[str, ...]
    strip_counts: dict[str, int]


def make_job_id(source: str, source_job_id: str) -> str:
    """Stable id for one posting of one source."""
    digest = hashlib.sha256(f"{source}\x00{source_job_id}".encode()).hexdigest()
    return f"j_{digest[:_JOB_ID_HEX]}"


def _url(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    try:
        return canonical_url(value)
    except ValueError:
        return None


def _currency(value: str | None) -> str | None:
    code = (value or "").strip().upper()
    return code if len(code) == _CURRENCY_LENGTH and code.isalpha() else None


def _field_problems(posting: RawPosting) -> list[str]:
    """Reasons that can be told from the raw fields alone, one per defect."""
    reasons: list[str] = []
    if not (posting.title or "").strip():
        reasons.append(RejectReason.EMPTY_TITLE)
    if not (posting.company_name or "").strip():
        reasons.append(RejectReason.MISSING_COMPANY)
    raw_date = posting.posted_at_raw
    if raw_date not in (None, "") and parse_timestamp(raw_date) is None:
        reasons.append(RejectReason.UNPARSEABLE_DATE)
    given = posting.source_url or posting.apply_url
    if not (given or "").strip():
        reasons.append(RejectReason.MISSING_SOURCE_URL)
    elif _url(posting.source_url or posting.apply_url) is None:
        reasons.append(RejectReason.INVALID_SOURCE_URL)
    return reasons


def _job_fields(posting: RawPosting, description_max_chars: int, counts: dict[str, int]) -> Any:
    cleaned = clean_description(posting.description or "", max_chars=description_max_chars)
    location = parse_location(posting.location_raw)
    has_salary = posting.salary_min is not None or posting.salary_max is not None
    company = (posting.company_name or "").strip()
    job_id = make_job_id(posting.source, posting.source_job_id)
    return {
        "job_id": job_id,
        "source": posting.source,
        "source_job_id": posting.source_job_id,
        "source_url": _url(posting.source_url) or _url(posting.apply_url),
        "apply_url": _url(posting.apply_url),
        "title": posting.title,
        "company_name": company,
        "company_norm": normalise_company(company),
        "location_raw": posting.location_raw or "",
        "city": location.city,
        "region": location.region,
        "country": location.country,
        "work_model": WorkModel.UNKNOWN,
        "employment_type": parse_employment_type(posting.employment_type_raw),
        "description_text": cleaned.text,
        "truncated": cleaned.truncated,
        "description_hash": cleaned.description_hash,
        "salary_min": posting.salary_min,
        "salary_max": posting.salary_max,
        "salary_currency": _currency(posting.salary_currency),
        "salary_period": parse_salary_period(posting.salary_period_raw) if has_salary else None,
        "salary_source": SalarySource.STRUCTURED if has_salary else SalarySource.NONE,
        "posted_at": parse_timestamp(posting.posted_at_raw),
        "first_seen_at": posting.fetched_at,
        "last_seen_at": posting.fetched_at,
        "role_family": RoleFamily.OTHER,
        "seniority": Seniority.UNKNOWN,
        "dedup_cluster_id": job_id,
        "is_canonical": True,
        "enrichment_version": UNENRICHED_VERSION,
        "provenance": {
            "normalise_version": NORMALISE_VERSION,
            "language": detect_language(cleaned.text),
            "pii_removed": dict(counts),
        },
        "pii_stripped": True,
    }


def _schema_reason(exc: ValidationError) -> str:
    fields = sorted({".".join(str(part) for part in e["loc"]) or "model" for e in exc.errors()})
    return f"{RejectReason.SCHEMA_INVALID}: {', '.join(fields)}"


def normalise_posting(
    posting: RawPosting, *, description_max_chars: int, already_stripped: bool = False
) -> NormalisedPosting:
    """Strip PII, then normalise and validate one posting (never raises on bad data).

    `already_stripped` skips the strip for a posting read back from `raw_posting`: the sink
    strips every row before its first write (FR-15), and stripping is idempotent, so a second
    pass finds nothing and was about half of the stage's run time.
    """
    if already_stripped:
        clean, counts = posting, {}
    else:
        stripped = strip_raw_posting(posting)
        clean, counts = stripped.posting, stripped.counts
    reasons = _field_problems(clean)
    if reasons:
        return NormalisedPosting(clean, None, tuple(reasons), counts)
    try:
        job = Job(**_job_fields(clean, description_max_chars, counts))
    except ValidationError as exc:
        return NormalisedPosting(clean, None, (_schema_reason(exc),), counts)
    return NormalisedPosting(clean, job, (), counts)
