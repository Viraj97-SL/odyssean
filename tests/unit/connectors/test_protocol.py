"""FR-3: the `Connector` protocol, `FetchContext` and `FetchStats` (run-id plumbing)."""

from collections.abc import AsyncIterator
from datetime import UTC, date, datetime

import httpx
import pytest

from odyssean.connectors.base import Connector, FetchContext, FetchStats
from odyssean.connectors.http.client import HttpClient
from odyssean.domain.employer import Employer
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
POLICY = SourcePolicy(
    source_id="fake_source",
    display_name="Fake",
    tier=SourceTier.OPT_IN,
    tos_url="https://example.com/tos",
    tos_reviewed_on=date(2026, 12, 1),
    rate_limit=RateLimit(requests_per_minute=60),
    publication=Publication.AGGREGATE_OK,
    attribution="Fake data",
    checks_robots_txt=False,
)


class FakeConnector:
    policy = POLICY

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        for employer in ctx.employers:
            yield ctx.posting(source_job_id=f"{employer.board_slug}-1", title="ML Engineer")
            ctx.stats.pages_fetched += 1


def _ctx(employers: list[Employer], *, max_postings: int | None = None) -> FetchContext:
    shared = HttpClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    return FetchContext(
        http=shared.for_source("fake_source", POLICY.rate_limit),
        run_id="run-1",
        employers=tuple(employers),
        max_postings=max_postings,
        now=lambda: NOW,
    )


def _employers(count: int) -> list[Employer]:
    return [
        Employer(employer_id=f"e{i}", name=f"Co {i}", ats_vendor="greenhouse", board_slug=f"co{i}")
        for i in range(count)
    ]


async def test_fake_connector_yields_rawpostings() -> None:
    """FR-3: a connector yields RawPostings stamped with source, run id and fetch time."""
    connector: Connector = FakeConnector()
    ctx = _ctx(_employers(2))
    postings = [p async for p in connector.fetch(ctx)]
    assert [p.source_job_id for p in postings] == ["co0-1", "co1-1"]
    assert all(p.source == "fake_source" and p.run_id == "run-1" for p in postings)
    assert all(p.fetched_at == NOW for p in postings)


async def test_stats_are_updated_by_the_connector() -> None:
    """FR-3: the connector reports its own fetch stats."""
    ctx = _ctx(_employers(3))
    _ = [p async for p in FakeConnector().fetch(ctx)]
    assert ctx.stats.postings_yielded == 3
    assert ctx.stats.pages_fetched == 3
    assert ctx.stats.complete is True


def test_cap_reached_and_incomplete_marking() -> None:
    """FR-3, FR-31: hitting the cap or an error marks the fetch incomplete with a reason."""
    ctx = _ctx(_employers(1), max_postings=1)
    assert ctx.cap_reached() is False
    ctx.posting(source_job_id="a")
    assert ctx.cap_reached() is True
    ctx.stats.mark_incomplete("cap reached")
    assert ctx.stats.complete is False
    assert ctx.stats.incomplete_reasons == ["cap reached"]


def test_stats_start_clean() -> None:
    stats = FetchStats()
    assert (stats.postings_yielded, stats.pages_fetched, stats.complete) == (0, 0, True)


def test_connector_without_policy_is_not_a_connector() -> None:
    """FR-4: the protocol requires a policy attribute."""

    class NoPolicy:
        async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
            yield ctx.posting(source_job_id="x")

    assert not isinstance(NoPolicy(), Connector)
    assert isinstance(FakeConnector(), Connector)


def test_context_requires_aware_clock() -> None:
    ctx = FetchContext(
        http=_ctx([]).http,
        run_id="r",
        now=lambda: datetime(2026, 1, 1),
    )
    with pytest.raises(ValueError, match="timezone"):
        ctx.posting(source_job_id="x")
