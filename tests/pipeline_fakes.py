"""Fake connectors and builders shared by the runner and report tests (no network)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import UTC, date, datetime
from typing import Any

import httpx

from odyssean.connectors.base import FetchContext
from odyssean.connectors.http.client import HttpClient
from odyssean.connectors.registry import SourceRegistry
from odyssean.domain.policy import Publication, RateLimit, SourcePolicy, SourceTier
from odyssean.domain.raw import RawPosting

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
REVIEWED = date(2026, 12, 1)


def make_policy(source_id: str, tier: SourceTier = SourceTier.DEFAULT_ON, **extra: Any) -> Any:
    fields: dict[str, Any] = {
        "source_id": source_id,
        "display_name": source_id.title(),
        "tier": tier,
        "tos_url": "https://example.com/terms",
        "tos_reviewed_on": REVIEWED,
        "rate_limit": RateLimit(requests_per_minute=6000, burst=100),
        "publication": Publication.AGGREGATE_OK,
        "attribution": "Data from a fake source",
        "checks_robots_txt": False,
        **extra,
    }
    return SourcePolicy(**fields)


def good_posting(ctx: FetchContext, n: int) -> RawPosting:
    return ctx.posting(
        source_job_id=f"{ctx.source_id}-{n}",
        title="Machine Learning Engineer",
        company_name="Acme Ltd",
        location_raw="London",
        source_url=f"https://example.com/{ctx.source_id}/{n}",
        description="Build models.",
    )


class FakeConnector:
    """Yields `count` good postings, then optionally raises `error` or marks incomplete."""

    def __init__(
        self,
        source_id: str,
        *,
        count: int = 2,
        error: Exception | None = None,
        incomplete: str | None = None,
        hosts: frozenset[str] | None = frozenset({"api.example.com"}),
        url: str | None = None,
        **policy_extra: Any,
    ) -> None:
        self.policy = make_policy(source_id, **policy_extra)
        self.count, self.error, self.incomplete, self.url = count, error, incomplete, url
        if hosts is not None:
            self.allowed_hosts = hosts
        self.seen_hosts: frozenset[str] | None = None

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        self.seen_hosts = ctx.http.allowed_hosts
        if self.url:
            await ctx.http.get(self.url)
        for n in range(self.count):
            yield good_posting(ctx, n)
        if self.incomplete:
            ctx.stats.mark_incomplete(self.incomplete)
        if self.error:
            raise self.error


def ok_handler(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={})


def make_http(handler: Callable[[httpx.Request], httpx.Response] = ok_handler) -> HttpClient:
    return HttpClient(
        transport=httpx.MockTransport(handler), max_attempts=1, backoff_base_seconds=0
    )


def make_registry(*connectors: FakeConnector, environ: dict[str, str] | None = None) -> Any:
    registry = SourceRegistry(environ=environ or {})
    for connector in connectors:
        registry.register(connector)
    return registry
