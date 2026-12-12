"""FR-7, AC-7, FR-14, T-25: the Workable connector, replayed from synthetic fixtures."""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx

from odyssean.connectors.ats.workable import WorkableConnector
from odyssean.connectors.base import Connector, FetchContext
from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.registry import SourceRegistry, SourceState
from odyssean.domain.employer import Employer, make_employer_id
from odyssean.domain.raw import RawPosting

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "ats" / "workable"
PAYLOAD = (FIXTURE / "widget_account.json").read_text(encoding="utf-8")
Handler = Callable[[httpx.Request], httpx.Response]
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
EMPLOYER = Employer(
    employer_id=make_employer_id("Tidewater Learning", "workable", "tidewater"),
    name="Tidewater Learning",
    ats_vendor="workable",
    board_slug="tidewater",
)


def _ctx(handler: Handler) -> FetchContext:
    shared = HttpClient(
        transport=httpx.MockTransport(handler), max_attempts=1, backoff_base_seconds=0
    )
    return FetchContext(
        http=WorkableConnector().build_client(shared),
        run_id="run-1",
        employers=(EMPLOYER,),
        now=lambda: NOW,
    )


async def _collect(ctx: FetchContext) -> list[RawPosting]:
    return [p async for p in WorkableConnector().fetch(ctx)]


def test_satisfies_connector_protocol_and_registers_default_on() -> None:
    registry = SourceRegistry(environ={})
    registry.register(WorkableConnector())
    assert isinstance(WorkableConnector(), Connector)
    assert registry.state("workable") is SourceState.ENABLED


async def test_parses_title_location_department_and_url() -> None:
    """AC-7: title, location, department and URL come through; absent salary is None."""
    requested: list[httpx.URL] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requested.append(request.url)
        return httpx.Response(200, text=PAYLOAD)

    ctx = _ctx(handle)
    postings = await _collect(ctx)

    assert len(postings) == 3
    first = postings[0]
    assert first.source == "workable"
    assert first.source_job_id == "5A1C0DE2B7"
    assert first.title == "Learning Analytics Engineer - EMEA Remote"
    assert first.company_name == "Tidewater Learning"
    assert first.location_raw == "Paris, Île-de-France, France"
    assert first.payload["department"] == "Platform"
    assert first.source_url == "https://apply.workable.test/j/5A1C0DE2B7"
    assert first.apply_url == "https://apply.workable.test/j/5A1C0DE2B7/apply"
    assert first.workplace_type_raw == "remote"
    assert first.employment_type_raw == "Full-time"
    assert first.description
    assert first.salary_min is None
    assert first.salary_max is None
    assert first.salary_currency is None
    assert ctx.stats.complete is True
    assert [(u.host, u.path) for u in requested] == [
        ("apply.workable.com", "/api/v1/widget/accounts/tidewater")
    ]
    assert requested[0].params["details"] == "true"


async def test_country_only_postings_keep_the_country_and_never_invent_a_city() -> None:
    """Postings with an empty city (hidden or country-only) yield just what the board gave."""
    postings = await _collect(_ctx(lambda r: httpx.Response(200, text=PAYLOAD)))
    by_id = {p.source_job_id: p for p in postings}
    assert by_id["7D20B8A9F4"].location_raw == "United States"
    assert by_id["7D20B8A9F4"].title == "Open Application"


async def test_unknown_account_is_skipped_and_marks_the_fetch_incomplete() -> None:
    ctx = _ctx(lambda r: httpx.Response(404, text="Not Found"))
    assert await _collect(ctx) == []
    assert ctx.stats.complete is False
    assert ctx.stats.incomplete_reasons == ["board not found: workable/tidewater"]
