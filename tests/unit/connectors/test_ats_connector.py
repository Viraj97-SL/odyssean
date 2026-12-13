"""FR-3, FR-14, FR-31 (SPEC-001 section 9): the ATS adapter base class."""

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, ClassVar

import httpx
import pytest
from ats_scrapers.models import Job
from ats_scrapers.scrapers.base import BaseScraper
from ats_scrapers.scrapers.greenhouse import GreenhouseScraper

from odyssean.connectors.ats.base import AtsConnector
from odyssean.connectors.base import Connector, FetchContext
from odyssean.connectors.http.client import HttpClient
from odyssean.domain.employer import Employer, make_employer_id
from odyssean.domain.errors import ParseError, PolicyViolation, ResponseTooLarge, SourceUnavailable
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

PAYLOAD = (
    Path(__file__).resolve().parents[2] / "fixtures" / "ats" / "greenhouse" / "board_jobs.json"
).read_text(encoding="utf-8")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
POLICY = SourcePolicy(
    source_id="greenhouse",
    display_name="Greenhouse job boards",
    tier=SourceTier.DEFAULT_ON,
    tos_url="https://www.greenhouse.com/legal",
    tos_reviewed_on=date(2026, 12, 12),
    rate_limit=RateLimit(requests_per_minute=60),
    publication=Publication.AGGREGATE_OK,
    attribution="Data from Greenhouse public job boards",
    checks_robots_txt=False,
)


class FakeGreenhouse(AtsConnector):
    vendor = "greenhouse"
    scraper_class: ClassVar[type[BaseScraper]] = GreenhouseScraper
    allowed_hosts = frozenset({"boards-api.greenhouse.io"})
    policy = POLICY

    def scraper_kwargs(self, employer: Employer) -> dict[str, Any]:
        return {"company_name": employer.name}

    def to_posting(self, ctx: FetchContext, employer: Employer, job: Job) -> RawPosting:
        return ctx.posting(
            source_job_id=str(job.ats_id),
            title=job.title,
            company_name=employer.name,
            source_url=str(job.url),
            payload={"slug": employer.board_slug},
        )


def _employer(slug: str, vendor: str | None = "greenhouse", *, active: bool = True) -> Employer:
    return Employer(
        employer_id=make_employer_id(slug, vendor, slug if vendor else None),
        name=slug.title(),
        ats_vendor=vendor,
        board_slug=slug if vendor else None,
        active=active,
    )


def _ctx(handler: Any, employers: list[Employer], **kwargs: Any) -> FetchContext:
    connector = FakeGreenhouse()
    shared = HttpClient(
        transport=httpx.MockTransport(handler), max_attempts=1, backoff_base_seconds=0
    )
    return FetchContext(
        http=connector.build_client(shared),
        run_id="run-1",
        employers=tuple(employers),
        now=lambda: NOW,
        **kwargs,
    )


async def _collect(ctx: FetchContext) -> list[RawPosting]:
    return [p async for p in FakeGreenhouse().fetch(ctx)]


def _boards(handler_map: dict[str, httpx.Response]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        slug = request.url.path.split("/")[3]
        return handler_map.get(slug, httpx.Response(404, text="{}"))

    return handler


def test_fake_connector_satisfies_the_protocol() -> None:
    assert isinstance(FakeGreenhouse(), Connector)


def test_build_client_always_passes_declared_hosts() -> None:
    """T-25: the client the base builds carries `allowed_hosts` and the policy's robots flag."""
    shared = HttpClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    client = FakeGreenhouse().build_client(shared)
    assert client.allowed_hosts == frozenset({"boards-api.greenhouse.io"})
    assert client.source_id == "greenhouse"


def test_subclass_without_declared_hosts_is_rejected() -> None:
    """T-25: an adapter that forgets `allowed_hosts` cannot be defined."""
    with pytest.raises(TypeError, match="allowed_hosts"):

        class NoHosts(AtsConnector):
            vendor = "greenhouse"
            scraper_class: ClassVar[type[BaseScraper]] = GreenhouseScraper
            policy = POLICY

            def to_posting(self, ctx: FetchContext, employer: Employer, job: Job) -> RawPosting:
                raise NotImplementedError


async def test_yields_a_rawposting_per_job_and_counts_pages() -> None:
    ctx = _ctx(_boards({"acme": httpx.Response(200, text=PAYLOAD)}), [_employer("acme")])
    postings = await _collect(ctx)
    assert len(postings) == 3
    assert {p.source for p in postings} == {"greenhouse"}
    assert all(p.run_id == "run-1" and p.fetched_at == NOW for p in postings)
    assert ctx.stats.postings_yielded == 3
    assert ctx.stats.pages_fetched == 1
    assert ctx.stats.complete is True


async def test_only_active_employers_of_this_vendor_are_fetched() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        return httpx.Response(200, text=PAYLOAD)

    employers = [
        _employer("acme"),
        _employer("off", active=False),
        _employer("other", vendor="lever"),
        Employer(employer_id="e_x", name="No Board"),
    ]
    await _collect(_ctx(handler, employers))
    assert requested == ["/v1/boards/acme/jobs"]


async def test_empty_board_marks_the_fetch_incomplete() -> None:
    """Section 9: an empty result might be a wrong slug; it must not let jobs be closed."""
    ctx = _ctx(_boards({"acme": httpx.Response(200, text='{"jobs": []}')}), [_employer("acme")])
    assert await _collect(ctx) == []
    assert ctx.stats.complete is False
    assert ctx.stats.incomplete_reasons == ["empty board: greenhouse/acme"]


async def test_missing_board_is_skipped_and_fetch_continues() -> None:
    """A 404 for one employer does not stop the others; the fetch is marked incomplete."""
    handler = _boards({"good": httpx.Response(200, text=PAYLOAD)})
    ctx = _ctx(handler, [_employer("gone"), _employer("good")])
    postings = await _collect(ctx)
    assert len(postings) == 3
    assert ctx.stats.complete is False
    assert ctx.stats.incomplete_reasons == ["board not found: greenhouse/gone"]


async def test_oversize_board_is_skipped_flagged_and_fetch_continues() -> None:
    """FR-31: one board over the size cap loses only that employer, and lifecycle will not close."""
    big = httpx.Response(200, content=b"x" * (11 * 1024 * 1024))
    handler = _boards({"huge": big, "good": httpx.Response(200, text=PAYLOAD)})
    ctx = _ctx(handler, [_employer("huge"), _employer("good")])
    postings = await _collect(ctx)
    assert len(postings) == 3
    assert {p.payload["slug"] for p in postings} == {"good"}
    assert ctx.stats.complete is False
    assert ctx.stats.incomplete_reasons == ["response too large, board skipped: greenhouse/huge"]


async def test_other_parse_errors_still_propagate() -> None:
    """Only the size cap is skipped per board; a malformed payload still fails the source."""
    handler = _boards({"acme": httpx.Response(200, text="not json")})
    with pytest.raises(ParseError) as caught:
        await _collect(_ctx(handler, [_employer("acme")]))
    assert not isinstance(caught.value, ResponseTooLarge)


async def test_source_down_propagates_for_the_runner_to_handle() -> None:
    handler = _boards({"acme": httpx.Response(503, text="down")})
    with pytest.raises(SourceUnavailable):
        await _collect(_ctx(handler, [_employer("acme")]))


async def test_policy_violation_propagates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example/x"})

    with pytest.raises(PolicyViolation):
        await _collect(_ctx(handler, [_employer("acme")]))


async def test_max_postings_cap_stops_and_marks_incomplete() -> None:
    ctx = _ctx(
        _boards({"acme": httpx.Response(200, text=PAYLOAD)}),
        [_employer("acme"), _employer("second")],
        max_postings=2,
    )
    postings = await _collect(ctx)
    assert len(postings) == 2
    assert ctx.stats.complete is False
    assert "cap" in ctx.stats.incomplete_reasons[0]


async def test_cap_reached_before_the_next_board_marks_incomplete() -> None:
    ctx = _ctx(
        _boards({"acme": httpx.Response(200, text=PAYLOAD)}),
        [_employer("acme"), _employer("second")],
        max_postings=3,
    )
    assert len(await _collect(ctx)) == 3
    assert ctx.stats.complete is False


def test_default_scraper_kwargs_are_empty() -> None:
    class Plain(FakeGreenhouse):
        scraper_kwargs = AtsConnector.scraper_kwargs

    assert Plain().scraper_kwargs(_employer("acme")) == {}
