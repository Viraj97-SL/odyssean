"""FR-27 (AC-27): every enriched field has provenance and the row carries `enrichment_version`."""

from decimal import Decimal

import pytest
from sqlalchemy import Engine, insert, select

from atalanta.config.settings import SalarySettings
from atalanta.connectors.registry import SourceRegistry
from atalanta.connectors.sponsor_register import SponsorRow, replace_register
from atalanta.domain.raw import RawPosting
from atalanta.enrich.job import ENRICHMENT_VERSION, EnrichContext, EnrichInput, enrich_job
from atalanta.enrich.sponsorship import SponsorIndex
from atalanta.enrich.stage import enrich_pending
from atalanta.normalise.store import normalise_postings
from atalanta.storage.tables import job_enrichment, metadata, run
from pipeline_fakes import NOW, make_policy

ENRICHED_FIELDS = {
    "role_family",
    "seniority",
    "work_model",
    "salary",
    "skills",
    "employer_is_licensed_sponsor",
    "offers_sponsorship",
    "citizens_only",
    "is_agency",
}


def _input(**changes: object) -> EnrichInput:
    fields: dict[str, object] = {
        "job_id": "j1",
        "source": "greenhouse",
        "title": "Senior Machine Learning Engineer",
        "company_norm": "acme analytics",
        "description_text": "Build PyTorch models. Salary £60,000 - £80,000 per annum. Hybrid.",
        "location_raw": "London",
    }
    return EnrichInput(**{**fields, **changes})  # type: ignore[arg-type]


def _ctx(*sponsors: str, uk: frozenset[str] = frozenset()) -> EnrichContext:
    return EnrichContext(SalarySettings(), SponsorIndex.from_names(sponsors), uk)


def test_every_enriched_field_has_provenance_and_version() -> None:
    """AC-27: version on the row, one provenance entry per enriched field."""
    row = enrich_job(_input(), _ctx("acme analytics"))
    assert row["enrichment_version"] == ENRICHMENT_VERSION
    assert row["provenance"]["enrichment_version"] == ENRICHMENT_VERSION
    assert set(row["provenance"]) >= ENRICHED_FIELDS
    assert row["role_family"] == "ml_engineer"
    assert row["seniority"] == "senior"
    assert row["employer_is_licensed_sponsor"] is True
    assert row["provenance"]["employer_is_licensed_sponsor"]["method"] == "exact"


def test_skills_are_never_taken_from_the_company_name() -> None:
    """T70: a company called Databricks is not a Databricks skill; text alone decides."""
    plain = enrich_job(
        _input(title="Analyst", company_norm="databricks", description_text="We build things."),
        _ctx(),
    )
    assert plain["skills"] == []
    mentioned = enrich_job(
        _input(
            title="Analyst",
            company_norm="databricks",
            description_text="Experience with Databricks.",
        ),
        _ctx(),
    )
    assert [s["label"] for s in mentioned["skills"]] == ["Databricks"]
    assert "company_name" not in EnrichInput.__dataclass_fields__


def test_agency_flag_comes_from_the_alias_list() -> None:
    agency = enrich_job(_input(company_norm="hays"), _ctx())
    assert agency["is_agency"] is True
    assert agency["provenance"]["is_agency"]["value"] is True
    assert enrich_job(_input(), _ctx())["is_agency"] is False


def test_salary_provenance_records_uk_source_flag() -> None:
    """The currency assumption depends on the source being UK-focused (policy flag)."""
    daily = _input(
        salary_min=Decimal(400), salary_max=Decimal(500), salary_period="day", salary_currency=None
    )
    uk = enrich_job(daily, _ctx(uk=frozenset({"greenhouse"})))
    other = enrich_job(daily, _ctx())
    assert uk["provenance"]["salary"]["uk_source"] is True
    assert uk["salary_annual_gbp_min"] == Decimal("88000.00")
    assert "currency_assumed_gbp" in uk["provenance"]["salary"]["annualisation"]["assumptions"]
    assert other["provenance"]["salary"]["uk_source"] is False
    assert other["salary_annual_gbp_min"] is None


def test_structured_work_model_beats_text_and_conflict_is_recorded() -> None:
    row = enrich_job(
        _input(workplace_type_raw="Remote", description_text="This is an onsite role."), _ctx()
    )
    assert row["work_model"] == "remote"
    assert row["provenance"]["work_model"]["conflict"]["text_value"] == "onsite"


def test_uk_focused_policy_flag_feeds_uk_source_ids() -> None:
    registry = SourceRegistry(environ={})

    class Fake:
        def __init__(self, source_id: str, uk: bool) -> None:
            self.policy = make_policy(source_id, uk_focused=uk)
            self.allowed_hosts = frozenset({"example.com"})

    registry.register(Fake("britain", True))  # type: ignore[arg-type]
    registry.register(Fake("elsewhere", False))  # type: ignore[arg-type]
    assert registry.uk_focused_ids() == frozenset({"britain"})


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


def _posting(**changes: object) -> RawPosting:
    fields: dict[str, object] = {
        "source": "greenhouse",
        "source_job_id": "1",
        "fetched_at": NOW,
        "title": "ML Engineer",
        "company_name": "Databricks",
        "location_raw": "London",
        "source_url": "https://example.com/1",
        "description": "Build models with PyTorch.",
        "workplace_type_raw": "Hybrid",
    }
    return RawPosting(**{**fields, **changes})  # type: ignore[arg-type]


def test_stage_enriches_pending_jobs_once(engine: Engine) -> None:
    """The stage reads the clean layer, joins the register, reads the raw workplace type."""
    row = SponsorRow(
        org_name="Databricks Ltd",
        org_name_norm="databricks",
        town_city=None,
        county=None,
        type_rating=None,
        route=None,
    )
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r1", started_at=NOW, status="running"))
        replace_register(conn, [row], NOW)
        normalise_postings(
            conn, "r1", [_posting()], description_max_chars=15_000, raw_retention_days=90
        )
        assert enrich_pending(conn, SalarySettings()) == 1
        assert enrich_pending(conn, SalarySettings()) == 0  # already enriched at this version
        stored = conn.execute(select(job_enrichment)).mappings().one()
    assert stored["work_model"] == "hybrid"
    assert stored["employer_is_licensed_sponsor"] is True
    labels = [s["label"] for s in stored["skills"]]
    assert "PyTorch" in labels
    assert "Databricks" not in labels  # not Databricks, the employer
    assert stored["provenance"]["work_model"]["source"] == "structured"
