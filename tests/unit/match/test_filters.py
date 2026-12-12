"""FR-15 (AC-15): hard filters before ranking, counts per filter, no-salary kept and flagged."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import Engine, insert

from odyssean.domain.job import Seniority, WorkModel
from odyssean.match.filters import HardFilters, apply_filters, filters_from_preferences
from odyssean.profile.models import Preferences
from odyssean.storage.tables import job, job_enrichment, metadata

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _job(job_id: str, **over: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    clean: dict[str, Any] = {
        "job_id": job_id,
        "source": "fake",
        "source_job_id": job_id,
        "source_url": f"https://example.org/{job_id}",
        "title": "ML Engineer",
        "company_name": "Acme",
        "company_norm": "acme",
        "location_raw": "London",
        "city": "London",
        "employment_type": "full_time",
        "description_text": "text",
        "truncated": False,
        "description_hash": "h" + job_id,
        "first_seen_at": NOW,
        "last_seen_at": NOW,
        "closed_at": None,
        "dedup_cluster_id": job_id,
        "is_canonical": True,
        "pii_stripped": True,
        "schema_version": 1,
    }
    enrich: dict[str, Any] = {
        "job_id": job_id,
        "role_family": "ml_engineer",
        "seniority": "mid",
        "work_model": "hybrid",
        "salary_source": "structured",
        "salary_annual_gbp_min": Decimal(60000),
        "salary_annual_gbp_max": Decimal(70000),
        "is_agency": False,
        "enrichment_version": "rules-1",
        "provenance": {},
    }
    for key, value in over.items():
        is_enrich = key in enrich or key.startswith(("offers", "citizens", "employer_is"))
        (enrich if is_enrich else clean)[key] = value
    return clean, enrich


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


def _load(engine: Engine, jobs: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
    with engine.begin() as conn:
        for clean, enrich in jobs:
            conn.execute(insert(job).values(**clean))
            conn.execute(insert(job_enrichment).values(**enrich))


def _run(engine: Engine, filters: HardFilters) -> Any:
    with engine.connect() as conn:
        return apply_filters(conn, filters)


def test_ac15_scenario(engine: Engine) -> None:
    """AC-15: below-floor removed, no-salary kept and flagged, counts per filter reported."""
    _load(
        engine,
        [
            _job("a-remote", work_model="remote", city=None, location_raw="Remote UK"),
            _job("b-hybrid-london"),
            _job("c-manchester", city="Manchester", location_raw="Manchester"),
            _job("d-low", salary_annual_gbp_min=Decimal(2000), salary_annual_gbp_max=Decimal(3000)),
            _job("e-nosalary", salary_annual_gbp_min=None, salary_annual_gbp_max=None),
        ],
    )
    result = _run(
        engine,
        HardFilters(
            locations=("London",),
            work_models=(WorkModel.REMOTE, WorkModel.HYBRID),
            salary_floor_gbp=50000,
        ),
    )
    assert result.kept_ids == ("a-remote", "b-hybrid-london", "e-nosalary")
    assert result.excluded == {"location": 1, "salary": 1}
    assert result.flags == {"e-nosalary": ("no_salary",)}
    assert result.considered == 5
    assert any("50000" in line for line in result.applied)


def test_closed_and_non_canonical_never_candidates(engine: Engine) -> None:
    _load(
        engine,
        [
            _job("open"),
            _job("closed", closed_at=NOW),
            _job("dupe", is_canonical=False),
        ],
    )
    result = _run(engine, HardFilters())
    assert result.kept_ids == ("open",)
    assert result.considered == 1
    assert result.excluded == {}


def test_job_without_enrichment_is_not_a_candidate(engine: Engine) -> None:
    clean, _ = _job("bare")
    with engine.begin() as conn:
        conn.execute(insert(job).values(**clean))
    assert _run(engine, HardFilters()).kept_ids == ()


def test_seniority_range_keeps_unknown_flagged(engine: Engine) -> None:
    _load(
        engine,
        [
            _job("jr", seniority="junior"),
            _job("mid"),
            _job("sr", seniority="senior"),
            _job("lead", seniority="lead_plus"),
            _job("unk", seniority="unknown"),
        ],
    )
    result = _run(engine, HardFilters(seniority_min=Seniority.MID, seniority_max=Seniority.SENIOR))
    assert result.kept_ids == ("mid", "sr", "unk")
    assert result.excluded == {"seniority": 2}
    assert result.flags == {"unk": ("seniority_unknown",)}


def test_employment_type_filter(engine: Engine) -> None:
    _load(engine, [_job("ft"), _job("ct", employment_type="contract")])
    result = _run(engine, HardFilters(employment_types=("full_time",)))
    assert result.kept_ids == ("ft",)
    assert result.excluded == {"employment_type": 1}


def test_sponsorship_excludes_citizens_only_and_known_no(engine: Engine) -> None:
    _load(
        engine,
        [
            _job("yes", offers_sponsorship=True),
            _job("citizens", citizens_only=True),
            _job("no", offers_sponsorship=False),
            _job("unlicensed", employer_is_licensed_sponsor=False),
            _job("unknown"),
        ],
    )
    result = _run(engine, HardFilters(needs_sponsorship=True))
    assert result.kept_ids == ("unknown", "yes")
    assert result.excluded == {"sponsorship": 3}
    assert result.flags == {"unknown": ("sponsorship_unknown",)}


def test_first_failing_filter_gets_the_count(engine: Engine) -> None:
    _load(engine, [_job("x", city="Leeds", location_raw="Leeds", work_model="onsite")])
    result = _run(engine, HardFilters(locations=("London",), work_models=(WorkModel.REMOTE,)))
    assert result.excluded == {"location": 1}


def test_no_filters_keeps_everything_in_job_id_order(engine: Engine) -> None:
    _load(engine, [_job("b"), _job("a")])
    result = _run(engine, HardFilters())
    assert result.kept_ids == ("a", "b")
    assert result.applied == ()


def test_filters_from_preferences() -> None:
    prefs = Preferences(
        locations=["London"],
        work_models=[WorkModel.REMOTE],
        salary_floor_gbp=40000,
        seniority_min=Seniority.JUNIOR,
        needs_sponsorship=True,
    )
    filters = filters_from_preferences(prefs, employment_types=("full_time",))
    assert filters.locations == ("London",)
    assert filters.salary_floor_gbp == 40000
    assert filters.employment_types == ("full_time",)
    assert filters.needs_sponsorship is True
