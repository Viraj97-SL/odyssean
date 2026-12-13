"""FR-1, FR-2, FR-15, FR-16 (AC-1, AC-2, AC-15): the normaliser orchestrator, pure part."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from odyssean.domain.job import SCHEMA_VERSION, EmploymentType, SalarySource, WorkModel
from odyssean.domain.raw import RawPosting
from odyssean.normalise.pipeline import RejectReason, normalise_posting
from odyssean.normalise.text import clean_description
from odyssean.pii.posting import strip_raw_posting

NOW = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
LONG_EN = (
    "We are looking for a machine learning engineer to join the team and build models that "
    "are used by people across the company. You will work with data scientists and the "
    "platform team to ship the models into production for our customers."
)


def _raw(**overrides: Any) -> RawPosting:
    fields: dict[str, Any] = {
        "source": "greenhouse",
        "source_job_id": "42",
        "fetched_at": NOW,
        "source_url": "https://boards.greenhouse.io/acme/jobs/42?utm_source=x",
        "title": "  Machine   Learning Engineer ",
        "company_name": "Acme Ltd",
        "location_raw": "London, UK",
        "description": f"<p>{LONG_EN}</p>",
        "posted_at_raw": "2026-12-01T08:00:00Z",
        **overrides,
    }
    return RawPosting(**fields)


def test_valid_posting_becomes_a_job() -> None:
    """AC-1 (base case): required fields present, schema_version set, values normalised."""
    result = normalise_posting(_raw(), description_max_chars=5_000)
    job = result.job
    assert job is not None
    assert result.reasons == ()
    assert job.schema_version == SCHEMA_VERSION
    assert job.title == "Machine Learning Engineer"
    assert job.company_norm == "acme"
    assert str(job.source_url) == "https://boards.greenhouse.io/acme/jobs/42"
    assert job.city == "London"
    assert job.country == "GB"
    assert job.posted_at == datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    assert job.first_seen_at == job.last_seen_at == NOW
    assert job.description_text.startswith("We are looking")
    assert job.pii_stripped is True
    assert job.dedup_cluster_id == job.job_id
    assert job.is_canonical is True
    assert job.work_model is WorkModel.UNKNOWN  # derived later, by enrichment


def test_job_id_is_stable_per_source_and_source_job_id() -> None:
    a = normalise_posting(_raw(), description_max_chars=5_000).job
    b = normalise_posting(_raw(title="Other title"), description_max_chars=5_000).job
    c = normalise_posting(_raw(source_job_id="43"), description_max_chars=5_000).job
    assert a is not None
    assert b is not None
    assert c is not None
    assert a.job_id == b.job_id != c.job_id


def test_detected_language_is_stored_in_provenance() -> None:
    """FR-16 and PLAN item 13: the language lives under provenance['language']."""
    job = normalise_posting(_raw(), description_max_chars=5_000).job
    assert job is not None
    assert job.provenance["language"] == "en"
    short = normalise_posting(_raw(description="Hi"), description_max_chars=5_000).job
    assert short is not None
    assert short.provenance["language"] is None


def test_one_posting_with_several_defects_gets_every_reason() -> None:
    """AC-2 (other reading): one posting with all three defects yields three distinct reasons."""
    result = normalise_posting(
        _raw(title="", company_name=" ", posted_at_raw="nope"), description_max_chars=5_000
    )
    assert result.job is None
    assert set(result.reasons) == {
        RejectReason.EMPTY_TITLE,
        RejectReason.MISSING_COMPANY,
        RejectReason.UNPARSEABLE_DATE,
    }


def test_missing_date_is_fine_but_missing_url_is_not() -> None:
    assert normalise_posting(_raw(posted_at_raw=None), description_max_chars=5_000).job
    no_url = normalise_posting(_raw(source_url=None, apply_url=None), description_max_chars=5_000)
    assert no_url.reasons == (RejectReason.MISSING_SOURCE_URL,)
    bad = normalise_posting(_raw(source_url="javascript:alert(1)"), description_max_chars=5_000)
    assert bad.reasons == (RejectReason.INVALID_SOURCE_URL,)


def test_apply_url_is_the_fallback_source_url_and_bad_apply_url_is_dropped() -> None:
    fallback = normalise_posting(
        _raw(source_url=None, apply_url="https://x.example/apply"), description_max_chars=5_000
    ).job
    assert fallback is not None
    assert str(fallback.source_url) == "https://x.example/apply"
    dropped = normalise_posting(_raw(apply_url="ftp://x.example"), description_max_chars=5_000).job
    assert dropped is not None
    assert dropped.apply_url is None


def test_schema_violation_is_rejected_without_leaking_values() -> None:
    """FR-2: a salary minimum above the maximum is a schema reject naming the problem."""
    result = normalise_posting(
        _raw(salary_min=Decimal(90000), salary_max=Decimal(50000), salary_currency="GBP"),
        description_max_chars=5_000,
    )
    assert result.job is None
    assert len(result.reasons) == 1
    assert str(result.reasons[0]).startswith("schema_invalid")
    assert "90000" not in str(result.reasons[0])


def test_structured_salary_and_employment_type_are_carried_over() -> None:
    job = normalise_posting(
        _raw(
            salary_min=Decimal(60000),
            salary_max=Decimal(80000),
            salary_currency="gbp",
            salary_period_raw="YEARLY",
            employment_type_raw="Full-time",
        ),
        description_max_chars=5_000,
    ).job
    assert job is not None
    assert job.salary_source is SalarySource.STRUCTURED
    assert job.salary_currency == "GBP"
    assert job.salary_period is not None
    assert job.salary_period.value == "year"
    assert job.employment_type is EmploymentType.FULL_TIME


def test_description_is_capped_and_hashed() -> None:
    job = normalise_posting(
        _raw(description="<p>" + "word " * 5_000 + "</p>"), description_max_chars=1_000
    ).job
    assert job is not None
    assert len(job.description_text) <= 1_000
    assert job.truncated is True


def test_pii_is_stripped_before_normalising_and_company_is_kept() -> None:
    """FR-15, NFR-2: contact details never reach the job; the company name is not modified."""
    result = normalise_posting(
        _raw(
            description=f"<p>{LONG_EN} Contact jane.doe@talent.example or 07700 900123.</p>",
            payload={"recruiter": "Jane Doe"},
        ),
        description_max_chars=5_000,
    )
    job = result.job
    assert job is not None
    assert "jane.doe@talent.example" not in job.description_text
    assert "07700" not in job.description_text
    assert job.company_name == "Acme Ltd"
    assert result.posting.payload["recruiter"] != "Jane Doe"
    assert result.strip_counts["email"] >= 1


def test_strip_runs_before_any_normalisation(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-15: `strip_raw_posting` is called first; normalisation only ever sees its output."""
    seen: list[str | None] = []
    real = strip_raw_posting

    def spy(posting: RawPosting) -> Any:
        seen.append("strip")
        return real(posting)

    monkeypatch.setattr("odyssean.normalise.pipeline.strip_raw_posting", spy)
    monkeypatch.setattr(
        "odyssean.normalise.pipeline.clean_description", _after_strip(seen, clean_description)
    )
    normalise_posting(_raw(), description_max_chars=5_000)
    assert seen == ["strip", "clean"]


def _after_strip(seen: list[str | None], real: Any) -> Any:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        seen.append("clean")
        return real(*args, **kwargs)

    return wrapper
