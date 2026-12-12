"""FR-1 (AC-1 base cases), FR-3, FR-21, FR-22, FR-24, FR-15: canonical Job and RawPosting models."""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from atalanta.domain.job import (
    SCHEMA_VERSION,
    EmploymentType,
    Job,
    RoleFamily,
    SalaryPeriod,
    SalarySource,
    Seniority,
    Skill,
    WorkModel,
)
from atalanta.domain.raw import RawPosting

NOW = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)


def make_job(**overrides: Any) -> Job:
    base: dict[str, Any] = {
        "job_id": "01JTESTJOB000000000000000A",
        "source": "greenhouse",
        "source_job_id": "12345",
        "source_url": "https://boards.greenhouse.io/example/jobs/12345",
        "title": "Machine Learning Engineer",
        "company_name": "Example Ltd",
        "company_norm": "example",
        "location_raw": "London, UK",
        "work_model": WorkModel.HYBRID,
        "employment_type": EmploymentType.FULL_TIME,
        "description_text": "Build models.",
        "truncated": False,
        "description_hash": "a" * 64,
        "salary_source": SalarySource.NONE,
        "first_seen_at": NOW,
        "last_seen_at": NOW,
        "role_family": RoleFamily.ML_ENGINEER,
        "seniority": Seniority.MID,
        "dedup_cluster_id": "01JTESTJOB000000000000000A",
        "is_canonical": True,
        "enrichment_version": "baseline-0",
        "provenance": {"role_family": "rule:v0"},
        "pii_stripped": True,
    }
    return Job(**{**base, **overrides})


def test_minimal_valid_job_sets_schema_version() -> None:
    """AC-1: a job with all required fields validates and carries schema_version."""
    job = make_job()
    assert job.schema_version == SCHEMA_VERSION == 1
    assert job.apply_url is None
    assert job.skills == []
    assert job.is_agency is False


def test_required_fields_enforced() -> None:
    with pytest.raises(ValidationError) as info:
        Job.model_validate({"source": "x"})
    missing = {str(error["loc"][0]) for error in info.value.errors()}
    assert {"job_id", "title", "company_norm", "description_hash", "pii_stripped"} <= missing


@pytest.mark.parametrize("field", ["title", "company_name", "source_job_id"])
def test_blank_required_text_rejected(field: str) -> None:
    with pytest.raises(ValidationError):
        make_job(**{field: "   "})


def test_title_whitespace_is_normalised() -> None:
    assert make_job(title="  Senior \n ML   Engineer ").title == "Senior ML Engineer"


def test_pii_stripped_must_be_true_to_persist() -> None:
    """FR-15: a job whose PII has not been stripped cannot be constructed."""
    with pytest.raises(ValidationError, match="pii_stripped"):
        make_job(pii_stripped=False)


def test_naive_datetimes_rejected_and_offsets_converted_to_utc() -> None:
    with pytest.raises(ValidationError):
        make_job(first_seen_at=datetime(2026, 12, 1, 9, 30))
    plus_one = timezone(timedelta(hours=1))
    job = make_job(posted_at=datetime(2026, 12, 1, 10, 30, tzinfo=plus_one))
    assert job.posted_at == NOW
    assert job.posted_at is not None
    assert job.posted_at.utcoffset() == timedelta(0)
    assert make_job(posted_at=None, closed_at=None).closed_at is None


def test_urls_must_be_http() -> None:
    with pytest.raises(ValidationError):
        make_job(source_url="javascript:alert(1)")
    with pytest.raises(ValidationError):
        make_job(apply_url="ftp://example.com/apply")


def test_salary_range_must_be_ordered_and_non_negative() -> None:
    ok = make_job(
        salary_min=Decimal("50000"),
        salary_max=Decimal("70000"),
        salary_currency="GBP",
        salary_period=SalaryPeriod.YEAR,
        salary_source=SalarySource.STRUCTURED,
    )
    assert ok.salary_max == Decimal("70000")
    with pytest.raises(ValidationError):
        make_job(salary_min=Decimal("70000"), salary_max=Decimal("50000"))
    with pytest.raises(ValidationError):
        make_job(salary_min=Decimal("-1"))
    with pytest.raises(ValidationError):
        make_job(salary_currency="pounds")


def test_skills_and_enums_validate() -> None:
    job = make_job(skills=[Skill(label="Python", alias="python3", esco_uri=None)])
    assert job.skills[0].label == "Python"
    with pytest.raises(ValidationError):
        make_job(role_family="wizard")
    with pytest.raises(ValidationError):
        make_job(seniority="godlike")


def test_role_family_covers_spec_taxonomy() -> None:
    """FR-21: the minimum taxonomy plus a non-guessing `other`."""
    assert {f.value for f in RoleFamily} >= {
        "ml_engineer",
        "data_scientist",
        "ai_engineer",
        "data_engineer",
        "research",
        "mlops",
        "analyst",
        "other",
    }
    assert {s.value for s in Seniority} == {
        "intern",
        "junior",
        "mid",
        "senior",
        "lead_plus",
        "unknown",
    }


def test_unknown_fields_rejected() -> None:
    with pytest.raises(ValidationError):
        make_job(match_score=0.9)


def test_job_is_immutable() -> None:
    job = make_job()
    with pytest.raises(ValidationError):
        job.title = "Changed"  # type: ignore[misc]  # frozen model: assignment must fail


def test_job_round_trips_through_json() -> None:
    job = make_job(skills=[Skill(label="PyTorch", alias="torch", esco_uri=None)])
    assert Job.model_validate_json(job.model_dump_json()) == job


def test_raw_posting_tolerates_missing_fields_for_later_rejection() -> None:
    """FR-2/FR-3: raw records are loose; the normaliser (not the model) rejects bad ones."""
    raw = RawPosting(source="lever", source_job_id="abc", fetched_at=NOW)
    assert raw.title is None
    assert raw.payload == {}


def test_raw_posting_requires_identity_and_aware_fetch_time() -> None:
    with pytest.raises(ValidationError):
        RawPosting.model_validate({"source": "lever"})
    with pytest.raises(ValidationError):
        RawPosting(source="lever", source_job_id="abc", fetched_at=datetime(2026, 1, 1))


def test_raw_posting_keeps_structured_salary_and_workplace_fields() -> None:
    """AC-6: structured salary and workplace data survive in the raw record."""
    raw = RawPosting(
        source="lever",
        source_job_id="abc",
        fetched_at=NOW,
        salary_min=Decimal("60000"),
        salary_max=Decimal("80000"),
        salary_currency="GBP",
        salary_period_raw="per-year-salary",
        workplace_type_raw="hybrid",
        payload={"id": "abc"},
    )
    assert raw.workplace_type_raw == "hybrid"
    assert raw.salary_min == Decimal("60000")


def test_unsupported_schema_version_rejected() -> None:
    with pytest.raises(ValidationError, match="schema_version"):
        make_job(schema_version=2)
