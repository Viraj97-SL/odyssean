"""Seed a throwaway jobs database with two synthetic postings (one matches, one does not)."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import insert

from odyssean.config.settings import Settings
from odyssean.domain.job import Skill
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job, job_enrichment, metadata

DEFAULT_SEEN = datetime(2026, 12, 13, tzinfo=UTC)
GAP_SKILL = Skill(label="Kubernetes", esco_uri="http://data.europa.eu/esco/skill/kubernetes")


def seed_jobs(settings: Settings, skills: list[Skill], seen_at: datetime = DEFAULT_SEEN) -> None:
    """`j-match` asks for the CV's own skills plus Kubernetes; `j-other` is unrelated."""
    engine = create_db_engine(settings)
    metadata.create_all(engine)
    held = ", ".join(s.label for s in skills)
    rows = [
        ("j-match", f"We need {held} and Kubernetes experience.", [*skills, GAP_SKILL]),
        ("j-other", "Pastry chef wanted for a bakery.", []),
    ]
    with engine.begin() as conn:
        for job_id, text, required in rows:
            clean, enrich = _job_rows(job_id, text, required, seen_at)
            conn.execute(insert(job).values(**clean))
            conn.execute(insert(job_enrichment).values(**enrich))
    engine.dispose()


def _job_rows(
    job_id: str, text: str, skills: list[Skill], now: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    clean = {
        "job_id": job_id, "source": "fake", "source_job_id": job_id,
        "source_url": f"https://example.org/{job_id}", "title": f"Engineer {job_id}",
        "company_name": "Acme", "company_norm": "acme", "location_raw": "London",
        "city": "London", "employment_type": "full_time", "description_text": text,
        "truncated": False, "description_hash": "h" + job_id, "first_seen_at": now,
        "last_seen_at": now, "closed_at": None, "dedup_cluster_id": job_id,
        "is_canonical": True, "pii_stripped": True, "schema_version": 1,
    }  # fmt: skip
    enrich = {
        "job_id": job_id, "role_family": "ml_engineer", "seniority": "mid",
        "work_model": "hybrid", "salary_source": "structured",
        "salary_annual_gbp_min": Decimal(60000), "salary_annual_gbp_max": Decimal(70000),
        "skills": [s.model_dump(mode="json") for s in skills], "is_agency": False,
        "enrichment_version": "rules-1", "provenance": {},
    }  # fmt: skip
    return clean, enrich
