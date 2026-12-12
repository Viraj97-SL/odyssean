"""FR-11 (AC-11), FR-14: DWP Work Hub connector. Fixtures are synthetic (see their README)."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from atalanta.connectors.base import FetchContext
from atalanta.connectors.dwp import DWP_POLICY, DwpConnector, parse_results
from atalanta.connectors.http.client import HttpClient
from atalanta.domain.errors import ParseError, PolicyViolation, SourceUnavailable
from atalanta.domain.policy import Publication, SourceTier
from atalanta.domain.raw import RawPosting
from conftest import FakeTime

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "dwp"
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
ROBOTS_OPEN = "User-agent: *\nDisallow: /account\n"


def _page(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class Site:
    """A fake Work Hub: page 1 and 2 per query, robots.txt, and a log of when requests came."""

    def __init__(self, fake: FakeTime, robots: str = ROBOTS_OPEN, status: int = 200) -> None:
        self.fake = fake
        self.robots = robots
        self.status = status
        self.pages = {"1": _page("results_page1.html"), "2": _page("results_page2.html")}
        self.times: list[float] = []
        self.urls: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.times.append(self.fake.now)
        self.urls.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=self.robots)
        if self.status != 200:
            return httpx.Response(self.status, text="blocked")
        page = request.url.params.get("page", "1")
        return httpx.Response(200, text=self.pages[page])


async def _run(
    site: Site, fake: FakeTime, connector: DwpConnector | None = None
) -> tuple[list[RawPosting], FetchContext]:
    shared = HttpClient(
        transport=httpx.MockTransport(site.handler),
        max_attempts=1,
        backoff_base_seconds=0,
        clock=fake.clock,
        sleep=fake.sleep,
    )
    connector = connector or DwpConnector(queries=("machine learning",), max_pages=2)
    ctx = FetchContext(http=connector.build_client(shared), run_id="r1", now=lambda: NOW)
    return [p async for p in connector.fetch(ctx)], ctx


def test_parse_results_reads_listings_and_next_link() -> None:
    page = parse_results(_page("results_page1.html"))
    assert page.has_results_list is True
    assert page.next_href == "/jobs?q=machine+learning&location=London&page=2"
    first = page.listings[0]
    assert (first.job_id, first.title) == ("WH-100234", "Junior Data Analyst")
    assert (first.employer, first.location) == ("Example Borough Council", "London")
    assert first.salary_text == "£32,000 to £38,000 a year"
    assert first.closing_text == "Closing date: 30 December 2026"
    assert page.listings[1].title == "Machine Learning Engineer & Researcher"
    assert page.listings[2].closing_text is None


def test_parse_results_flags_a_changed_layout() -> None:
    page = parse_results(_page("results_changed_layout.html"))
    assert (page.has_results_list, page.listings) == (False, [])
    assert parse_results(_page("results_empty.html")).has_results_list is True


async def test_fetch_yields_deduplicated_postings(fake_time: FakeTime) -> None:
    postings, ctx = await _run(Site(fake_time), fake_time)
    assert [p.source_job_id for p in postings] == [
        "WH-100234",
        "WH-100871",
        "WH-101002",
        "WH-101555",
    ]
    first = postings[0]
    assert first.source == "dwp_work_hub"
    assert first.source_url == "https://www.jobs.service.gov.uk/jobs/WH-100234"
    assert (first.title, first.company_name, first.location_raw) == (
        "Junior Data Analyst",
        "Example Borough Council",
        "London",
    )
    assert "£32,000 to £38,000 a year" in (first.description or "")
    assert ctx.stats.complete is True
    assert ctx.stats.pages_fetched == 2


async def test_rate_and_publication_policy(fake_time: FakeTime) -> None:
    """AC-11: no faster than the declared rate; aggregate_noncommercial with attribution."""
    assert DWP_POLICY.tier is SourceTier.DEFAULT_ON
    assert DWP_POLICY.publication is Publication.AGGREGATE_NONCOMMERCIAL
    assert DWP_POLICY.attribution.strip() != ""
    assert "DWP" in DWP_POLICY.attribution or "Department for Work and Pensions" in (
        DWP_POLICY.attribution
    )
    assert DWP_POLICY.personal_use_only is True
    assert DWP_POLICY.checks_robots_txt is True
    assert DWP_POLICY.rate_limit.requests_per_minute <= 2

    site = Site(fake_time)
    await _run(site, fake_time)
    assert len(site.times) >= 3  # robots.txt plus two result pages
    gaps = [b - a for a, b in zip(site.times, site.times[1:], strict=False)]
    minimum = 60 / DWP_POLICY.rate_limit.requests_per_minute
    assert all(gap >= minimum - 1e-6 for gap in gaps), gaps


async def test_robots_txt_disallow_stops_the_fetch(fake_time: FakeTime) -> None:
    site = Site(fake_time, robots="User-agent: *\nDisallow: /jobs\n")
    with pytest.raises(PolicyViolation):
        await _run(site, fake_time)
    assert all(u.endswith("/robots.txt") for u in site.urls)


async def test_blocked_site_is_source_unavailable(fake_time: FakeTime) -> None:
    """The live site answered 403 to our User-Agent on 2026-12-12; we do not disguise it."""
    with pytest.raises(SourceUnavailable):
        await _run(Site(fake_time, status=403), fake_time)


async def test_changed_layout_is_a_parse_error(fake_time: FakeTime) -> None:
    site = Site(fake_time)
    site.pages["1"] = _page("results_changed_layout.html")
    with pytest.raises(ParseError, match="layout"):
        await _run(site, fake_time)


async def test_empty_results_are_not_an_error(fake_time: FakeTime) -> None:
    site = Site(fake_time)
    site.pages["1"] = _page("results_empty.html")
    postings, ctx = await _run(site, fake_time)
    assert postings == []
    assert ctx.stats.complete is True


async def test_page_cap_marks_the_fetch_incomplete(fake_time: FakeTime) -> None:
    connector = DwpConnector(queries=("machine learning",), max_pages=1)
    postings, ctx = await _run(Site(fake_time), fake_time, connector)
    assert len(postings) == 3
    assert ctx.stats.complete is False


async def test_requests_stay_on_the_declared_host(fake_time: FakeTime) -> None:
    site = Site(fake_time)
    site.pages["1"] = _page("results_page1.html").replace(
        "/jobs?q=machine+learning&amp;location=London&amp;page=2",
        "https://evil.example.com/jobs?page=2",
    )
    with pytest.raises(PolicyViolation):
        await _run(site, fake_time)
