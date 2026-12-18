"""Route `ats-scrapers` through our shared HTTP client (ADR-0003 conditions 3 and 4, T-25, T-30).

The library is only ever used from adapters. Every request it makes is sent through a transport
that hands it to a `SourceClient`, so the identifying User-Agent, pacing, retries, size and time
limits, conditional requests and the declared-host list all apply (FR-14). Proxy settings are
always cleared (`proxy=""`), so `ATS_SCRAPERS_PROXY` and the standard proxy variables cannot
reroute traffic. The library's own retry loop is bypassed for our errors: they are raised as a
`BridgeError`, a `ScraperError` the library re-raises at once, and mapped back to the typed errors
of FR-3 here. Only GET is carried; the library's best-effort HEAD checks therefore fail closed
and count as inconclusive on its side, which is what we want (no extra hosts, no extra requests).
"""

from __future__ import annotations

from typing import Any, Final

import httpx
from ats_scrapers.exceptions import CompanyNotFoundError, ScraperError
from ats_scrapers.fetch import MalformedJSONError, RetryExhaustedError
from ats_scrapers.models import Job
from ats_scrapers.scrapers.base import BaseScraper

from odyssean.connectors.http.client import SourceClient
from odyssean.domain.errors import (
    BoardNotFound,
    ConnectorError,
    ParseError,
    PolicyViolation,
    SourceUnavailable,
)

# Headers the library sets that must not override ours or change transport behaviour.
_DROPPED_HEADERS: Final = frozenset(
    {
        "host", "user-agent", "accept-encoding", "connection", "content-length", "cookie",
        "authorization", "proxy-authorization", "if-none-match", "if-modified-since",
    }
)  # fmt: skip
_PARSE_FAILURES: Final = (KeyError, TypeError, AttributeError, ValueError)
_MAX_DETAIL_CHARS: Final = 200
HTTP_ERROR_STATUS: Final = 400


class BridgeError(ScraperError):
    """Carries one of our typed errors through the library without triggering its retries."""

    def __init__(self, error: ConnectorError) -> None:
        super().__init__(str(error))
        self.error = error


class SharedClientTransport(httpx.AsyncBaseTransport):
    """An httpx transport that sends GET requests through a `SourceClient`."""

    def __init__(self, client: SourceClient, *, keep_first_body: bool = False) -> None:
        if client.allowed_hosts is None:
            raise ValueError("the ATS bridge requires a SourceClient built with allowed_hosts")
        self._client = client
        self._keep_first_body = keep_first_body
        # The first successful response, kept only on request: the board listing, from which a
        # connector may read the company name the vendor states (board check).
        self.first_body: bytes | None = None
        self.failures: list[str] = []  # failed GETs by kind, including ones the library hides

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            raise BridgeError(
                PolicyViolation(
                    f"{request.method} is not supported through the shared client",
                    source=self._client.source_id,
                )
            )
        headers = {k: v for k, v in request.headers.items() if k.lower() not in _DROPPED_HEADERS}
        try:
            response = await self._client.get(str(request.url), headers=headers)
        except ConnectorError as error:
            self.failures.append(type(error).__name__)
            raise BridgeError(error) from error
        if response.status_code >= HTTP_ERROR_STATUS:  # plain 4xx come back as responses
            self.failures.append(f"HTTP {response.status_code}")
        elif self._keep_first_body and self.first_body is None:
            self.first_body = response.content
        return response


def make_scraper[ScraperT: BaseScraper](
    scraper_class: type[ScraperT],
    slug: str,
    client: SourceClient,
    *,
    keep_first_body: bool = False,
    **kwargs: Any,
) -> ScraperT:
    """Build a scraper that sends everything through `client` and ignores proxy settings."""
    scraper = scraper_class(slug, proxy="", **kwargs)
    # a few scrapers take no transport argument, so it is set afterwards
    scraper.transport = SharedClientTransport(client, keep_first_body=keep_first_body)
    return scraper


def _detail(exc: BaseException) -> str:
    return str(exc)[:_MAX_DETAIL_CHARS]


def map_error(exc: Exception, *, source: str) -> ConnectorError:
    """Translate a library failure into the typed error a connector may raise (FR-3)."""
    if isinstance(exc, BridgeError):
        return exc.error
    if isinstance(exc, CompanyNotFoundError):
        return BoardNotFound(f"board not found: {_detail(exc)}", source=source)
    if isinstance(exc, MalformedJSONError):
        return ParseError(f"response was not valid JSON: {_detail(exc)}", source=source)
    if isinstance(exc, RetryExhaustedError):
        return SourceUnavailable(f"request failed: {_detail(exc)}", source=source)
    if isinstance(exc, ScraperError):
        return ParseError(f"scraper failed: {_detail(exc)}", source=source)
    return ParseError(f"unexpected payload shape ({type(exc).__name__})", source=source)


def swallowed_failures(scraper: BaseScraper) -> list[str]:
    """Request failures during a fetch that returned normally: the library hid them.

    It treats a failed per-posting detail request (a 404, a rate limit, our `PolicyViolation`)
    as a posting without a description. When the fetch itself succeeded, every recorded failure
    was therefore swallowed, so the fetch was degraded even though it returned jobs.
    """
    transport = scraper.transport
    return list(transport.failures) if isinstance(transport, SharedClientTransport) else []


def first_response_body(scraper: BaseScraper) -> bytes | None:
    """The first successful response of a scraper built with `keep_first_body`, else None."""
    transport = scraper.transport
    return transport.first_body if isinstance(transport, SharedClientTransport) else None


async def fetch_board_jobs(scraper: BaseScraper, *, source: str) -> list[Job]:
    """Fetch one board, raising only our typed errors."""
    try:
        return await scraper.afetch()
    except (ScraperError, *_PARSE_FAILURES) as exc:
        raise map_error(exc, source=source) from exc
