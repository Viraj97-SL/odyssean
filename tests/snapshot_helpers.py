"""Builders for snapshot tests: synthetic postings only (no real job data)."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, insert

from odyssean.snapshot.rows import PostingRow
from odyssean.storage.tables import job, job_enrichment, metadata

WEEK = "2026-W50"  # Monday 2026-12-07
MONDAY = date(2026, 12, 7)


def posting_row(**overrides: Any) -> PostingRow:
    fields: dict[str, Any] = {
        "source": "greenhouse",
        "company_norm": "acme",
        "company_name": "Acme Ltd",
        "is_agency": False,
        "role_family": "ml_engineer",
        "seniority": "mid",
        "work_model": "hybrid",
        "location": "London",
        "skills": frozenset({"Python"}),
        "salary_gbp": None,
        "licensed_sponsor": None,
        "offers_sponsorship": None,
        "week_offset": 0,
    }
    fields.update(overrides)
    return PostingRow(**fields)


def many(count: int, **overrides: Any) -> list[PostingRow]:
    return [posting_row(**overrides) for _ in range(count)]


def seed_jobs(engine: Engine, jobs: Iterable[dict[str, Any]]) -> None:
    """Insert clean + curated rows; each dict may override the defaults below."""
    metadata.create_all(engine)
    stamp = datetime(2026, 12, 9, 10, tzinfo=UTC)
    with engine.begin() as conn:
        for i, spec in enumerate(jobs):
            job_id = spec.get("job_id", f"j{i:05d}")
            week_back = spec.get("weeks_back", 0)
            seen = spec.get("seen", stamp - timedelta(weeks=week_back))
            conn.execute(
                insert(job).values(
                    job_id=job_id,
                    source=spec.get("source", "greenhouse"),
                    source_job_id=job_id,
                    source_url="https://example.invalid/job",
                    title="Synthetic ML Engineer",
                    company_name=spec.get("company_name", "Acme Ltd"),
                    company_norm=spec.get("company_norm", "acme"),
                    location_raw="London",
                    city=spec.get("city", "London"),
                    region=spec.get("region", "London"),
                    country=spec.get("country", "GB"),
                    description_text=spec.get("description", f"SECRET-DESC-{job_id}"),
                    truncated=False,
                    description_hash=f"h{job_id}",
                    posted_at=spec.get("posted_at"),
                    first_seen_at=seen,
                    last_seen_at=spec.get("last_seen", seen),
                    closed_at=spec.get("closed_at"),
                    dedup_cluster_id=job_id,
                    is_canonical=spec.get("is_canonical", True),
                    pii_stripped=True,
                    schema_version=1,
                )
            )
            conn.execute(
                insert(job_enrichment).values(
                    job_id=job_id,
                    role_family=spec.get("role_family", "ml_engineer"),
                    seniority=spec.get("seniority", "mid"),
                    work_model=spec.get("work_model", "hybrid"),
                    salary_source=spec.get("salary_source", "structured"),
                    salary_annual_gbp_min=spec.get("salary_min"),
                    salary_annual_gbp_max=spec.get("salary_max"),
                    skills=[{"label": s} for s in spec.get("skills", ["Python"])],
                    employer_is_licensed_sponsor=spec.get("licensed"),
                    offers_sponsorship=spec.get("offers"),
                    is_agency=spec.get("is_agency", False),
                    enrichment_version="rules-1",
                    provenance={},
                )
            )


def source_policy(source_id: str, publication: str = "aggregate_ok", **extra: Any) -> Any:
    """A valid `SourcePolicy` for gate tests (reviewed recently unless overridden)."""
    from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier

    fields: dict[str, Any] = {
        "source_id": source_id,
        "display_name": source_id.title(),
        "tier": SourceTier.DEFAULT_ON,
        "tos_url": "https://example.com/terms",
        "tos_reviewed_on": date(2026, 11, 1),
        "rate_limit": RateLimit(requests_per_minute=60),
        "publication": Publication(publication),
        "attribution": f"Data from {source_id.title()}",
        "checks_robots_txt": False,
    }
    fields.update(extra)
    return SourcePolicy(**fields)


TODAY = date(2026, 12, 12)
