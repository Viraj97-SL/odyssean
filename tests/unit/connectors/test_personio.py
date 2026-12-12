"""FR-7, AC-7, FR-14, T-25, T-07: the Personio XML connector, replayed from synthetic fixtures."""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from odyssean.connectors.ats.personio import PersonioConnector
from odyssean.connectors.base import Connector, FetchContext
from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.registry import SourceRegistry, SourceState
from odyssean.domain.employer import Employer, make_employer_id
from odyssean.domain.errors import ParseError, PolicyViolation, SourceUnavailable
from odyssean.domain.raw import RawPosting

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ats" / "personio"
FEED_EN = (FIXTURES / "feed_en.xml").read_text(encoding="utf-8")
FEED_DEFAULT = (FIXTURES / "feed_default_language.xml").read_text(encoding="utf-8")
Handler = Callable[[httpx.Request], httpx.Response]
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


def _employer(slug: str = "northwind", name: str = "Northwind Robotics") -> Employer:
    return Employer(
        employer_id=make_employer_id(name, "personio", slug),
        name=name,
        ats_vendor="personio",
        board_slug=slug,
    )


def _ctx(
    handler: Handler,
    employers: tuple[Employer, ...] | None = None,
    max_postings: int | None = None,
) -> FetchContext:
    boards = employers if employers is not None else (_employer(),)
    shared = HttpClient(
        transport=httpx.MockTransport(handler), max_attempts=1, backoff_base_seconds=0
    )
    return FetchContext(
        http=PersonioConnector().build_client(shared, boards),
        run_id="run-1",
        employers=boards,
        now=lambda: NOW,
        max_postings=max_postings,
    )


def _xml(text: str) -> Handler:
    return lambda request: httpx.Response(200, text=text)


async def _collect(ctx: FetchContext) -> list[RawPosting]:
    return [p async for p in PersonioConnector().fetch(ctx)]


def test_satisfies_connector_protocol_and_registers_default_on() -> None:
    registry = SourceRegistry(environ={})
    registry.register(PersonioConnector())
    assert isinstance(PersonioConnector(), Connector)
    assert registry.state("personio") is SourceState.ENABLED


async def test_parses_title_location_department_and_url() -> None:
    """AC-7: title, location, department and URL come through; absent salary is None."""
    requested: list[httpx.URL] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requested.append(request.url)
        return httpx.Response(200, text=FEED_EN)

    ctx = _ctx(handle)
    postings = await _collect(ctx)

    assert len(postings) == 3
    first = postings[0]
    assert first.source == "personio"
    assert first.source_job_id == "7100201"
    assert first.title == "(Junior) Field Service Engineer - Warehouse Robotics (d/f/m)"
    assert first.company_name == "Northwind Robotics"
    assert first.location_raw == "Berlin | Munich"
    assert first.payload["department"] == "Field Operations"
    assert first.source_url == "https://northwind.jobs.personio.de/job/7100201"
    assert first.employment_type_raw == "full-time"
    assert first.posted_at_raw == "2026-12-03T10:48:56+00:00"
    assert first.salary_min is None
    assert first.salary_max is None
    assert first.salary_currency is None
    assert ctx.stats.complete is True
    assert [(u.host, u.path) for u in requested] == [("northwind.jobs.personio.de", "/xml")]


async def test_requests_english_and_records_the_language() -> None:
    """Personio serves German unless asked; the request and the record both say English."""
    requested: list[httpx.URL] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requested.append(request.url)
        return httpx.Response(200, text=FEED_EN)

    postings = await _collect(_ctx(handle))
    assert requested[0].params["language"] == "en"
    assert {p.payload["language_requested"] for p in postings} == {"en"}


async def test_description_is_html_from_the_combined_body() -> None:
    postings = await _collect(_ctx(_xml(FEED_EN)))
    assert all(p.description and "<p>" in p.description for p in postings)
    assert "impact at Northwind" in str(postings[0].description)


async def test_feed_without_descriptions_gives_none_not_an_empty_string() -> None:
    """The default-language feed of this board carries no descriptions at all."""
    postings = await _collect(_ctx(_xml(FEED_DEFAULT)))
    assert len(postings) == 1
    assert postings[0].description is None
    assert postings[0].title


@pytest.mark.parametrize(
    "body",
    [
        "not xml at all",
        "<html><body>maintenance</body></html>",
        '<?xml version="1.0"?><workzag-jobs><position><id>1</id>',
    ],
)
async def test_unparseable_feed_raises_a_typed_error(body: str) -> None:
    with pytest.raises(ParseError):
        await _collect(_ctx(_xml(body)))


async def test_doctype_and_entity_declarations_are_refused() -> None:
    """T-07: a billion-laughs style payload is rejected before parsing."""
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE workzag-jobs [<!ENTITY a "aaaa">]>'
        "<workzag-jobs><position><id>1</id><name>&a;</name></position></workzag-jobs>"
    )
    with pytest.raises(ParseError, match="DOCTYPE"):
        await _collect(_ctx(_xml(bomb)))


async def test_position_without_id_or_name_raises_a_parse_error() -> None:
    feed = "<workzag-jobs><position><office>Berlin</office></position></workzag-jobs>"
    with pytest.raises(ParseError):
        await _collect(_ctx(_xml(feed)))


async def test_unknown_tenant_is_skipped_and_marks_the_fetch_incomplete() -> None:
    ctx = _ctx(lambda r: httpx.Response(404, text="Not Found"))
    assert await _collect(ctx) == []
    assert ctx.stats.incomplete_reasons == ["board not found: personio/northwind"]
    assert ctx.stats.complete is False


async def test_empty_feed_marks_the_fetch_incomplete() -> None:
    ctx = _ctx(_xml('<?xml version="1.0"?><workzag-jobs></workzag-jobs>'))
    assert await _collect(ctx) == []
    assert ctx.stats.incomplete_reasons == ["empty board: personio/northwind"]


async def test_server_error_propagates_for_the_runner() -> None:
    with pytest.raises(SourceUnavailable):
        await _collect(_ctx(lambda r: httpx.Response(503, text="down")))


async def test_slug_that_is_not_a_host_label_is_skipped_without_a_request() -> None:
    requested: list[httpx.URL] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requested.append(request.url)
        return httpx.Response(200, text=FEED_EN)

    ctx = _ctx(handle, (_employer("evil.example.com", "Evil"), _employer("ok-co", "Ok")))
    postings = await _collect(ctx)
    assert [u.host for u in requested] == ["ok-co.jobs.personio.de"]
    assert len(postings) == 3
    assert ctx.stats.complete is False


async def test_hosts_are_declared_per_employer_and_fail_closed() -> None:
    """T-25: a client built without the employers' hosts refuses to contact any host."""
    shared = HttpClient(transport=httpx.MockTransport(_xml(FEED_EN)), max_attempts=1)
    ctx = FetchContext(
        http=PersonioConnector().build_client(shared),
        run_id="run-1",
        employers=(_employer(),),
        now=lambda: NOW,
    )
    with pytest.raises(PolicyViolation):
        await _collect(ctx)


def test_build_client_declares_one_host_per_active_personio_board() -> None:
    shared = HttpClient(transport=httpx.MockTransport(_xml(FEED_EN)))
    off = _employer("old").model_copy(update={"active": False})
    other = Employer(employer_id="e_x", name="X", ats_vendor="lever", board_slug="x")
    client = PersonioConnector().build_client(shared, (_employer("acme"), off, other))
    assert client.allowed_hosts == frozenset({"acme.jobs.personio.de"})


async def test_max_postings_cap_stops_and_marks_incomplete() -> None:
    ctx = _ctx(_xml(FEED_EN), max_postings=2)
    assert len(await _collect(ctx)) == 2
    assert ctx.stats.complete is False
