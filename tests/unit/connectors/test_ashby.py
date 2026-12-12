"""FR-6, AC-6: the Ashby connector against recorded boards (with and without compensation)."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx

from odyssean.connectors.ats.ashby import AshbyConnector
from odyssean.connectors.base import Connector, FetchContext
from odyssean.connectors.http.client import HttpClient
from odyssean.domain.employer import Employer, make_employer_id
from odyssean.domain.raw import RawPosting

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ats" / "ashby"
WITH_PAY = (FIXTURES / "job_board_with_pay.json").read_text(encoding="utf-8")
NO_PAY = (FIXTURES / "job_board.json").read_text(encoding="utf-8")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
EMPLOYER = Employer(
    employer_id=make_employer_id("Acme", "ashby", "acme"),
    name="Acme",
    ats_vendor="ashby",
    board_slug="acme",
)


def _ctx(handler: httpx.MockTransport) -> tuple[AshbyConnector, FetchContext]:
    connector = AshbyConnector()
    shared = HttpClient(transport=handler, max_attempts=1, backoff_base_seconds=0)
    ctx = FetchContext(
        http=connector.build_client(shared), run_id="r1", employers=(EMPLOYER,), now=lambda: NOW
    )
    return connector, ctx


async def _fetch(payload: str) -> tuple[list[RawPosting], list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=payload)

    connector, ctx = _ctx(httpx.MockTransport(handler))
    return [p async for p in connector.fetch(ctx)], seen


def test_is_a_connector_with_a_default_on_policy() -> None:
    connector = AshbyConnector()
    assert isinstance(connector, Connector)
    assert connector.policy.source_id == "ashby"
    assert connector.policy.tier.value == "default_on"


async def test_compensation_range_is_preserved() -> None:
    """AC-6: the Salary component of the compensation tier reaches the RawPosting."""
    postings, _ = await _fetch(WITH_PAY)
    assert len(postings) == 3
    remote, onsite = postings[1], postings[2]
    assert (remote.salary_min, remote.salary_max) == (Decimal(95000), Decimal(130000))
    assert (onsite.salary_min, onsite.salary_max) == (Decimal(71000), Decimal(98000))
    assert onsite.salary_currency == "GBP"
    assert onsite.salary_period_raw == "YEAR"


async def test_workplace_type_beats_the_is_remote_flag() -> None:
    """AC-6: a hybrid posting with isRemote=true stays hybrid (the structured type is kept)."""
    postings, _ = await _fetch(WITH_PAY)
    assert [p.workplace_type_raw for p in postings] == ["hybrid", "remote", "onsite"]


async def test_other_fields_map() -> None:
    postings, _ = await _fetch(WITH_PAY)
    first = postings[0]
    assert first.source == "ashby"
    assert first.company_name == "Acme"
    assert first.title == "Customer Experience Associate - London"
    assert str(first.source_url).startswith("https://jobs.ashbyhq.com/")
    assert first.location_raw == "London, UK"
    assert first.employment_type_raw == "FULL_TIME"
    assert first.posted_at_raw is not None
    assert first.description
    assert first.payload["department"]


async def test_board_without_pay_has_no_salary_and_keeps_is_remote() -> None:
    postings, _ = await _fetch(NO_PAY)
    assert len(postings) == 2
    assert all(p.salary_min is None and p.salary_max is None for p in postings)
    assert postings[0].workplace_type_raw == "remote"
    assert "Ireland" in postings[0].payload["locations"]


async def test_single_get_with_compensation_requested() -> None:
    """T-25: one GET to the declared host; the library's hosted-page HEAD check never leaves."""
    _, seen = await _fetch(WITH_PAY)
    assert [(r.method, str(r.url)) for r in seen] == [
        (
            "GET",
            "https://api.ashbyhq.com/posting-api/job-board/acme?includeCompensation=true",
        )
    ]


async def test_unknown_board_is_skipped_not_fatal() -> None:
    """A wrong slug (API 404, then the hosted page 404) skips the board and marks incomplete."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(404, text="{}")

    connector, ctx = _ctx(httpx.MockTransport(handler))
    assert [p async for p in connector.fetch(ctx)] == []
    assert ctx.stats.complete is False
    assert ctx.stats.incomplete_reasons == ["board not found: ashby/acme"]
    assert set(seen) <= {"api.ashbyhq.com", "jobs.ashbyhq.com"}
