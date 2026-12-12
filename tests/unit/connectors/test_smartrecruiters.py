"""FR-7, AC-7, FR-14, T-25: the SmartRecruiters connector, replayed from recorded fixtures."""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from atalanta.connectors.ats.smartrecruiters import SmartRecruitersConnector
from atalanta.connectors.base import Connector, FetchContext
from atalanta.connectors.http.client import HttpClient
from atalanta.connectors.registry import SourceRegistry, SourceState
from atalanta.domain.employer import Employer, make_employer_id
from atalanta.domain.errors import ParseError
from atalanta.domain.raw import RawPosting

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ats" / "smartrecruiters"
Handler = Callable[[httpx.Request], httpx.Response]
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
EMPLOYER = Employer(
    employer_id=make_employer_id("SmartRecruiters", "smartrecruiters", "smartrecruiters"),
    name="SmartRecruiters",
    ats_vendor="smartrecruiters",
    board_slug="smartrecruiters",
)


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _handler(requested: list[httpx.URL], *, detail_status: int = 200) -> Handler:
    def handle(request: httpx.Request) -> httpx.Response:
        requested.append(request.url)
        path = request.url.path
        if path.endswith("/postings"):
            return httpx.Response(200, text=_read("postings.json"))
        if detail_status != 200:
            return httpx.Response(detail_status, text="{}")
        return httpx.Response(200, text=_read(f"posting_{path.rsplit('/', 1)[1]}.json"))

    return handle


def _ctx(handler: Handler) -> FetchContext:
    connector = SmartRecruitersConnector()
    shared = HttpClient(
        transport=httpx.MockTransport(handler), max_attempts=1, backoff_base_seconds=0
    )
    return FetchContext(
        http=connector.build_client(shared),
        run_id="run-1",
        employers=(EMPLOYER,),
        now=lambda: NOW,
    )


async def _collect(ctx: FetchContext) -> list[RawPosting]:
    return [p async for p in SmartRecruitersConnector().fetch(ctx)]


def test_satisfies_connector_protocol_and_registers_default_on() -> None:
    registry = SourceRegistry(environ={})
    registry.register(SmartRecruitersConnector())
    assert isinstance(SmartRecruitersConnector(), Connector)
    assert registry.state("smartrecruiters") is SourceState.ENABLED


async def test_parses_title_location_department_and_url() -> None:
    """AC-7: title, location, department and URL come through; absent salary is None."""
    requested: list[httpx.URL] = []
    ctx = _ctx(_handler(requested))
    postings = await _collect(ctx)

    assert len(postings) == 2
    first = postings[0]
    assert first.source == "smartrecruiters"
    assert first.source_job_id == "744000164793960"
    assert first.title == "Senior Engineering Operations Specialist (Delivery Coaching)"
    assert first.company_name == "SmartRecruiters"
    assert first.location_raw is not None
    assert "Poland" in first.location_raw
    assert first.payload["department"] == "Engineering"
    assert first.source_url is not None
    assert first.source_url.startswith("https://jobs.smartrecruiters.com/smartrecruiters/")
    assert first.workplace_type_raw == "remote"
    assert first.employment_type_raw == "Full-time"
    assert first.description
    assert first.run_id == "run-1"
    assert first.fetched_at == NOW
    assert first.salary_min is None
    assert first.salary_max is None
    assert first.salary_currency is None
    assert ctx.stats.complete is True


async def test_only_the_declared_host_is_contacted() -> None:
    """T-25: listing and detail requests all stay on api.smartrecruiters.com."""
    requested: list[httpx.URL] = []
    await _collect(_ctx(_handler(requested)))
    assert requested  # listing plus one detail per posting
    assert {u.host for u in requested} == {"api.smartrecruiters.com"}
    assert len(requested) == 3


async def test_failed_detail_keeps_the_listing_row_without_description() -> None:
    """The listing carries the structured fields; a detail failure only loses the body."""
    postings = await _collect(_ctx(_handler([], detail_status=404)))
    assert len(postings) == 2
    assert all(p.description is None for p in postings)
    assert all(p.title for p in postings)


async def test_failed_detail_marks_the_fetch_degraded_with_a_count() -> None:
    """FR-31: the library hides failed detail requests, so the bridge counts them (T47)."""
    ctx = _ctx(_handler([], detail_status=404))
    await _collect(ctx)
    assert ctx.stats.complete is False
    assert ctx.stats.detail_failures == 2
    assert any("2 posting detail fetches failed" in r for r in ctx.stats.incomplete_reasons)
    assert any("HTTP 404 x2" in r for r in ctx.stats.incomplete_reasons)


async def test_healthy_details_leave_the_fetch_complete() -> None:
    ctx = _ctx(_handler([]))
    await _collect(ctx)
    assert ctx.stats.complete is True
    assert ctx.stats.detail_failures == 0


async def test_malformed_listing_raises_a_typed_error() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=json.dumps({"content": [{"id": "1"}]}))

    with pytest.raises(ParseError):
        await _collect(_ctx(handle))
