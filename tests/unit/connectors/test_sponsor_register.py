"""FR-9 (AC-9), NFR-8: Home Office sponsor register connector, on recorded fixtures only."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import Engine, func, select

from atalanta.connectors.http.client import HttpClient, SourceClient
from atalanta.connectors.registry import SourceRegistry, SourceState
from atalanta.connectors.sponsor_register import (
    CSV_HOST,
    MAX_REGISTER_BYTES,
    PAGE_URL,
    SPONSOR_POLICY,
    RefreshOutcome,
    SponsorRegisterConnector,
    find_csv_url,
    parse_register,
    refresh_register,
)
from atalanta.domain.errors import ParseError, SourceUnavailable
from atalanta.domain.policy import Publication, SourceTier
from atalanta.storage.tables import metadata, sponsor

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "sponsor_register"
CSV_URL = (
    "https://assets.publishing.service.gov.uk/media/6b1bbe9432c9f5eec411ede7/"
    "SP_-_Worker_and_Temporary_Worker_Web_Register_-_2026-12-11.csv"
)
T0 = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
WINDOW = timedelta(days=7)


def _text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class Site:
    """An in-memory gov.uk: serves a page and a CSV, counts every request."""

    def __init__(self, page: str = "publication_page.html", csv: str = "register_sample.csv"):
        self.page = _text(page)
        self.csv = (FIXTURES / csv).read_bytes()
        self.requests: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        if str(request.url) == PAGE_URL:
            return httpx.Response(200, text=self.page)
        if str(request.url) == CSV_URL:
            return httpx.Response(200, content=self.csv, headers={"Content-Type": "text/csv"})
        return httpx.Response(404)

    @property
    def data_requests(self) -> list[str]:
        return [u for u in self.requests if not u.endswith("/robots.txt")]


class FakeTime:
    """A clock whose sleep advances it, so the declared request rate costs no real time."""

    def __init__(self) -> None:
        self.now = 1000.0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def _client(site: Site) -> SourceClient:
    fake = FakeTime()
    shared = HttpClient(
        transport=httpx.MockTransport(site.handler),
        max_attempts=1,
        backoff_base_seconds=0,
        clock=fake.clock,
        sleep=fake.sleep,
    )
    return SponsorRegisterConnector().build_client(shared)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


def _row_count(engine: Engine) -> int:
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(sponsor)).scalar_one()


async def _refresh(engine: Engine, site: Site, now: datetime) -> RefreshOutcome:
    with engine.begin() as conn:
        return await refresh_register(_client(site), conn, now=now, max_age=WINDOW)


def test_find_csv_url_reads_the_attachment_link() -> None:
    assert find_csv_url(_text("publication_page.html")) == CSV_URL


def test_find_csv_url_raises_parse_error_without_a_csv_link() -> None:
    """AC-9: the page layout changed and no CSV link is found."""
    with pytest.raises(ParseError, match="no CSV"):
        find_csv_url(_text("publication_page_no_csv.html"))


def test_find_csv_url_ignores_links_to_other_hosts() -> None:
    page = '<a href="https://evil.example.com/register.csv">register</a>'
    with pytest.raises(ParseError):
        find_csv_url(page)


def test_parse_register_trims_and_normalises() -> None:
    rows = parse_register((FIXTURES / "register_sample.csv").read_bytes())
    assert len(rows) == 20
    by_name = {r.org_name: r for r in rows}
    emerge = by_name["Emerge Management & Communications Limited"]
    assert (emerge.town_city, emerge.county) == ("London", "Westminster")
    assert emerge.org_name_norm == "emerge management and communications"
    assert by_name["MODE AGENCE LTD"].type_rating == "Temporary Worker (A rating)"
    assert "Global Business" in str(by_name["Lemas Real Estate UK Ltd 15362523"].route)
    assert (
        by_name["MASS COMPLETE PROPERTY SOLUTIONS LTD"].town_city == "Hertfordshire, United Kingdom"
    )


def test_parse_register_rejects_a_changed_layout() -> None:
    with pytest.raises(ParseError, match="columns"):
        parse_register((FIXTURES / "register_changed_layout.csv").read_bytes())


def test_parse_register_rejects_an_empty_table() -> None:
    header = "Organisation Name,Town/City,County,Type & Rating,Route\r\n"
    with pytest.raises(ParseError, match="no rows"):
        parse_register(header.encode())


def test_parse_register_rejects_undecodable_bytes() -> None:
    with pytest.raises(ParseError):
        parse_register(b"\xff\xfe\x00bad")


async def test_cache_and_layout_change(engine: Engine) -> None:
    """AC-9: second run in the window makes no request; a layout change keeps the old table."""
    site = Site()
    first = await _refresh(engine, site, T0)
    assert (first.loaded, first.rows) == (True, 20)
    assert _row_count(engine) == 20
    requests_after_first = len(site.requests)

    second = await _refresh(engine, site, T0 + timedelta(days=2))
    assert second.loaded is False
    assert len(site.requests) == requests_after_first, "no network request inside the window"
    assert _row_count(engine) == 20

    broken = Site(page="publication_page_no_csv.html")
    with pytest.raises(ParseError):
        await _refresh(engine, broken, T0 + timedelta(days=8))
    assert _row_count(engine) == 20, "the previous table is kept on ParseError"


async def test_refresh_after_the_window_replaces_rather_than_appends(engine: Engine) -> None:
    site = Site()
    await _refresh(engine, site, T0)
    again = await _refresh(engine, site, T0 + timedelta(days=8))
    assert again.loaded is True
    assert _row_count(engine) == 20
    assert len(site.data_requests) == 4  # page and CSV, twice


async def test_a_changed_csv_layout_keeps_the_previous_table(engine: Engine) -> None:
    await _refresh(engine, Site(), T0)
    changed = Site(csv="register_changed_layout.csv")
    with pytest.raises(ParseError):
        await _refresh(engine, changed, T0 + timedelta(days=8))
    assert _row_count(engine) == 20


async def test_http_failure_keeps_the_previous_table(engine: Engine) -> None:
    await _refresh(engine, Site(), T0)
    down = Site()
    down.page = ""
    down.handler = lambda request: httpx.Response(404)  # type: ignore[method-assign]
    with pytest.raises(SourceUnavailable):
        await _refresh(engine, down, T0 + timedelta(days=8))
    assert _row_count(engine) == 20


def test_policy_and_registry_entry() -> None:
    """FR-9, FR-4: default-on, aggregate_ok, attribution, declared hosts, large-file cap."""
    assert SPONSOR_POLICY.tier is SourceTier.DEFAULT_ON
    assert SPONSOR_POLICY.publication is Publication.AGGREGATE_OK
    assert "Open Government Licence" in SPONSOR_POLICY.attribution
    assert SPONSOR_POLICY.checks_robots_txt is True
    assert CSV_HOST in SponsorRegisterConnector.allowed_hosts
    assert MAX_REGISTER_BYTES > 11 * 1024 * 1024  # the register is about 11 MB today
    registry = SourceRegistry(environ={})
    registry.register(SponsorRegisterConnector())
    assert registry.state("sponsor_register") is SourceState.ENABLED


async def test_the_connector_yields_no_postings(engine: Engine) -> None:
    """A reference connector: it feeds the sponsor table, not the posting stream."""
    from atalanta.connectors.base import FetchContext

    ctx = FetchContext(http=_client(Site()), run_id="r1")
    assert [p async for p in SponsorRegisterConnector().fetch(ctx)] == []
