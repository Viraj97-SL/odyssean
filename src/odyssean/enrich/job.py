"""Enrich one clean job into the curated row (FR-21 to FR-27).

`enrich_job` is pure: the same input and context always give the same row, which is what lets the
curated layer be rebuilt identically (AC-28). Every enriched field gets a provenance entry
(FR-27) and the row carries `enrichment_version`.

Skills, role family, seniority, salary and sponsorship text signals are read from the title and
description only. The company name is never scanned: names such as "Snowflake" or "Databricks"
are employers, not skills (T70 finding).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Final

from odyssean.config.settings import SalarySettings
from odyssean.dedup.agency import is_agency
from odyssean.domain.job import Skill
from odyssean.enrich.role_family import RoleFamilyMatch, classify_role_family
from odyssean.enrich.salary import ExtractedSalary, extract_salary
from odyssean.enrich.salary_annual import AnnualSalary, annualise_salary
from odyssean.enrich.seniority import SeniorityMatch, classify_seniority
from odyssean.enrich.skills import extract_skills
from odyssean.enrich.sponsorship import (
    SponsorIndex,
    SponsorMatch,
    TextSponsorship,
    match_sponsor,
    text_sponsorship,
)
from odyssean.enrich.work_model import WorkModelResult, derive_work_model
from odyssean.normalise.language import detect_language

ENRICHMENT_VERSION: Final = "rules-1"
SKILL_TEXT_SOURCE: Final = "title+description"


@dataclass(frozen=True)
class EnrichInput:
    """The clean-layer fields enrichment reads (never the company name, only its normal form)."""

    job_id: str
    source: str
    title: str
    company_norm: str
    description_text: str
    location_raw: str
    salary_min: Decimal | None = None
    salary_max: Decimal | None = None
    salary_currency: str | None = None
    salary_period: str | None = None
    workplace_type_raw: str | None = None  # structured vendor value, from the raw layer if kept


@dataclass(frozen=True)
class EnrichContext:
    """Everything enrichment needs besides the job: settings, the register, UK-focused sources."""

    salary: SalarySettings
    sponsors: SponsorIndex
    uk_sources: frozenset[str] = frozenset()
    sponsor_memo: dict[str, SponsorMatch] = field(
        default_factory=dict, compare=False, repr=False
    )  # per-company join results for one pass


def _salary(
    job: EnrichInput, ctx: EnrichContext, text: str
) -> tuple[ExtractedSalary, AnnualSalary, bool]:
    found = extract_salary(
        salary_min=job.salary_min,
        salary_max=job.salary_max,
        currency=job.salary_currency,
        period_raw=job.salary_period,
        text=text,
    )
    uk_source = job.source in ctx.uk_sources
    return found, annualise_salary(found, ctx.salary, uk_source=uk_source), uk_source


def _salary_provenance(
    found: ExtractedSalary, annual: AnnualSalary, uk_source: bool
) -> dict[str, Any]:
    def text(value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    return {
        "source": found.source.value,
        "uk_source": uk_source,
        "as_extracted": {
            "min": text(found.minimum),
            "max": text(found.maximum),
            "currency": found.currency,
            "period": found.period.value if found.period else None,
        },
        "annualisation": annual.provenance,
    }


def _sponsor_match(job: EnrichInput, ctx: EnrichContext) -> SponsorMatch:
    memo = ctx.sponsor_memo
    if job.company_norm not in memo:
        memo[job.company_norm] = match_sponsor(job.company_norm, ctx.sponsors)
    return memo[job.company_norm]


@dataclass(frozen=True)
class _Parts:
    role: RoleFamilyMatch
    level: SeniorityMatch
    work: WorkModelResult
    found: ExtractedSalary
    annual: AnnualSalary
    uk_source: bool
    skills: list[Skill]
    sponsor: SponsorMatch
    signal: TextSponsorship
    agency: bool
    language: str | None


def _provenance(parts: _Parts) -> dict[str, Any]:
    sponsor, signal = parts.sponsor, parts.signal
    return {
        "enrichment_version": ENRICHMENT_VERSION,
        "language": parts.language,
        "role_family": {
            "value": parts.role.family.value,
            "rule": parts.role.rule,
            "source": parts.role.source,
        },
        "seniority": {
            "value": parts.level.level.value,
            "rule": parts.level.rule,
            "source": parts.level.source,
        },
        "work_model": parts.work.provenance(),
        "salary": _salary_provenance(parts.found, parts.annual, parts.uk_source),
        "skills": {
            "source": SKILL_TEXT_SOURCE,
            "count": len(parts.skills),
            "aliases": {s.label: s.alias for s in parts.skills},
        },
        "employer_is_licensed_sponsor": {
            "value": sponsor.licensed,
            "method": sponsor.method,
            "score": sponsor.score,
            "matched_name": sponsor.matched_name,
        },
        "offers_sponsorship": {"value": signal.offers_sponsorship, "source": "text"},
        "citizens_only": {"value": signal.citizens_only, "source": "text"},
        "is_agency": {"value": parts.agency, "rule": "agency_alias_list"},
    }


def enrich_job(job: EnrichInput, ctx: EnrichContext) -> dict[str, Any]:
    """The `job_enrichment` row for `job` (column name to value), provenance included."""
    text = f"{job.title}\n{job.description_text}"
    found, annual, uk_source = _salary(job, ctx, text)
    parts = _Parts(
        role=classify_role_family(job.title, job.description_text),
        level=classify_seniority(job.title, job.description_text),
        work=derive_work_model(
            workplace_type_raw=job.workplace_type_raw,
            title=job.title,
            location_raw=job.location_raw,
            description=job.description_text,
        ),
        found=found,
        annual=annual,
        uk_source=uk_source,
        skills=extract_skills(text),
        sponsor=_sponsor_match(job, ctx),
        signal=text_sponsorship(job.description_text),
        agency=is_agency(job.company_norm),
        language=detect_language(job.description_text),
    )
    return {
        "job_id": job.job_id,
        "role_family": parts.role.family.value,
        "seniority": parts.level.level.value,
        "work_model": parts.work.work_model.value,
        "salary_source": found.source.value,
        "salary_annual_gbp_min": annual.annual_gbp_min,
        "salary_annual_gbp_max": annual.annual_gbp_max,
        "skills": [s.model_dump(mode="json") for s in parts.skills],
        "employer_is_licensed_sponsor": parts.sponsor.licensed,
        "offers_sponsorship": parts.signal.offers_sponsorship,
        "citizens_only": parts.signal.citizens_only,
        "is_agency": parts.agency,
        "enrichment_version": ENRICHMENT_VERSION,
        "provenance": _provenance(parts),
    }
