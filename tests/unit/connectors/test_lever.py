"""FR-6, AC-6: the Lever connector against synthetic postings (with and without pay)."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from odyssean.connectors.ats.lever import LeverConnector
from odyssean.connectors.base import Connector, FetchContext
from odyssean.connectors.http.client import HttpClient
from odyssean.domain.employer import Employer, make_employer_id
from odyssean.domain.raw import RawPosting

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ats" / "lever"
WITH_PAY = (FIXTURES / "postings_with_pay.json").read_text(encoding="utf-8")
LONDON = (FIXTURES / "postings.json").read_text(encoding="utf-8")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


def _employer(slug: str) -> Employer:
    return Employer(
        employer_id=make_employer_id(slug, "lever", slug),
        name=slug.title(),
        ats_vendor="lever",
        board_slug=slug,
    )


async def _fetch(payload: str, slug: str = "acme") -> tuple[list[RawPosting], list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=payload)

    connector = LeverConnector()
    shared = HttpClient(
        transport=httpx.MockTransport(handler), max_attempts=1, backoff_base_seconds=0
    )
    ctx: Any = FetchContext(
        http=connector.build_client(shared),
        run_id="r1",
        employers=(_employer(slug),),
        now=lambda: NOW,
    )
    return [p async for p in connector.fetch(ctx)], seen


def test_is_a_connector_with_a_default_on_policy() -> None:
    connector = LeverConnector()
    assert isinstance(connector, Connector)
    assert connector.policy.source_id == "lever"
    assert connector.policy.tier.value == "default_on"


async def test_structured_salary_is_preserved() -> None:
    """AC-6: salaryRange min, max, currency and interval reach the RawPosting."""
    postings, _ = await _fetch(WITH_PAY)
    eur, usd, unpaid = postings
    assert (eur.salary_min, eur.salary_max, eur.salary_currency) == (
        Decimal(84000),
        Decimal(132000),
        "EUR",
    )
    assert eur.salary_period_raw == "YEAR"
    assert (usd.salary_min, usd.salary_max, usd.salary_currency) == (
        Decimal(231000),
        Decimal(289000),
        "USD",
    )
    assert (unpaid.salary_min, unpaid.salary_max, unpaid.salary_currency) == (None, None, None)


async def test_workplace_type_is_structured() -> None:
    postings, _ = await _fetch(WITH_PAY)
    assert [p.workplace_type_raw for p in postings] == ["onsite", "onsite", "remote"]


async def test_other_fields_map_and_payload_is_small() -> None:
    postings, _ = await _fetch(WITH_PAY)
    first = postings[0]
    assert first.source == "lever"
    assert first.company_name == "Acme"
    assert first.source_job_id
    assert first.title == "Applied ML Engineer (f/m/d)"
    assert str(first.source_url).startswith("https://jobs.lever.test/")
    assert first.location_raw == "Bochum"
    assert first.employment_type_raw == "Employee / Full-Time"
    assert first.posted_at_raw is not None
    assert first.description
    assert first.payload["department"] == "Product Development"
    assert first.payload["team"] == "Applied Research"
    assert "categories" not in first.payload  # the library's raw blob is not stored


async def test_london_fixture_hybrid_and_onsite_without_pay() -> None:
    postings, _ = await _fetch(LONDON, slug="marlowe")
    assert len(postings) == 2
    assert {p.workplace_type_raw for p in postings} <= {"hybrid", "onsite"}
    assert all(p.salary_min is None for p in postings)
    assert all(p.location_raw == "London, United Kingdom" for p in postings)


async def test_requests_stay_on_the_declared_host() -> None:
    """T-25: one GET to the US API host; the library's HEAD page check never leaves."""
    _, seen = await _fetch(WITH_PAY)
    assert [(r.method, str(r.url)) for r in seen] == [
        ("GET", "https://api.lever.co/v0/postings/acme?mode=json")
    ]
