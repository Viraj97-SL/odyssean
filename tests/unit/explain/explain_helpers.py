"""Shared synthetic fixtures for the explain tests (no personal data)."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from odyssean.domain.job import Job, Skill
from odyssean.profile.models import Preferences, ScoringSkill, ScoringView

NOW = datetime(2026, 12, 1, tzinfo=UTC)
ESCO = "http://data.europa.eu/esco/skill/"
PYTORCH, SQL, DOCKER, SPARK = (ESCO + x for x in ("pytorch", "sql", "docker", "spark"))
DESCRIPTION = "We use PyTorch daily. You will write SQL, ship with Docker and tune Spark jobs."


def make_job(**over: Any) -> Job:
    data: dict[str, Any] = {
        "job_id": "j1",
        "source": "fake",
        "source_job_id": "1",
        "source_url": "https://example.org/1",
        "title": "ML Engineer",
        "company_name": "Acme",
        "company_norm": "acme",
        "location_raw": "London, UK",
        "city": "London",
        "work_model": "hybrid",
        "employment_type": "full_time",
        "description_text": DESCRIPTION,
        "truncated": False,
        "description_hash": "h",
        "salary_source": "structured",
        "salary_annual_gbp_min": Decimal(60000),
        "salary_annual_gbp_max": Decimal(75000),
        "first_seen_at": NOW,
        "last_seen_at": NOW,
        "role_family": "ml_engineer",
        "seniority": "mid",
        "skills": [
            Skill(label="PyTorch", esco_uri=PYTORCH),
            Skill(label="SQL", esco_uri=SQL),
            Skill(label="Docker", esco_uri=DOCKER),
            Skill(label="Spark", esco_uri=SPARK),
        ],
        "dedup_cluster_id": "c1",
        "is_canonical": True,
        "enrichment_version": "rules-1",
        "provenance": {},
        "pii_stripped": True,
    }
    data.update(over)
    return Job(**data)


def make_view(labels: tuple[tuple[str, str | None], ...], **prefs: Any) -> ScoringView:
    return ScoringView(
        skills=[
            ScoringSkill(
                skill=Skill(label=label, esco_uri=uri),
                method="alias",
                confidence=1.0,
                strength="listed",
            )
            for label, uri in labels
        ],
        preferences=Preferences(**prefs),
    )
