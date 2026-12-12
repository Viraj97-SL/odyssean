"""Shared HTTP client (FR-14, NFR-3, T-22).

One `HttpClient` per run owns the connection pool; each connector gets a `SourceClient` from
`for_source`, which adds that source's pacing, retry and circuit-breaker state.

Behaviour:
- Identifying User-Agent on every request.
- Requests are paced by the source's `RateLimit` before every attempt, retries included.
- Retries (default 3 attempts) with exponential backoff and full jitter on 5xx, 429 and
  transport errors; `Retry-After` is honoured, but a wait above `max_retry_after_seconds` is
  refused (`RateLimited`) rather than stalling the run.
- 401 and 403 stop immediately (`SourceUnavailable`); other 4xx (for example 404) are returned
  to the connector, which knows what they mean.
- Logs carry host, path and status only, never query strings (they may hold API keys).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from email.utils import parsedate_to_datetime
from types import TracebackType
from typing import Final, Self
from urllib.parse import urlsplit

import httpx

from atalanta import __version__
from atalanta.connectors.http.breaker import CircuitBreaker
from atalanta.connectors.http.ratelimit import Clock, RequestPacer, Sleep
from atalanta.domain.errors import RateLimited, SourceUnavailable
from atalanta.domain.policy import RateLimit

logger = logging.getLogger("atalanta.http")

DEFAULT_USER_AGENT: Final = f"atalanta/{__version__} (self-hosted job-market toolkit; open source)"
DEFAULT_MAX_ATTEMPTS: Final = 3
DEFAULT_FAILURE_THRESHOLD: Final = 5
DEFAULT_TIMEOUT_SECONDS: Final = 30.0
DEFAULT_BACKOFF_BASE_SECONDS: Final = 0.5
DEFAULT_MAX_RETRY_AFTER_SECONDS: Final = 120.0
RETRYABLE_STATUS: Final = frozenset({500, 502, 503, 504})
REFUSED_STATUS: Final = frozenset({401, 403})
HTTP_TOO_MANY_REQUESTS: Final = 429


def parse_retry_after(value: str | None) -> float | None:
    """Seconds to wait from a `Retry-After` header (delta-seconds or HTTP-date)."""
    if value is None:
        return None
    text = value.strip()
    if text.isdigit():
        return float(text)
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    return max(0.0, when.timestamp() - time.time())


class HttpClient:
    """Owns the connection pool and the policies shared by all sources in a run."""

    def __init__(
        self,
        *,
        user_agent: str = DEFAULT_USER_AGENT,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS,
        max_retry_after_seconds: float = DEFAULT_MAX_RETRY_AFTER_SECONDS,
        clock: Clock = time.monotonic,
        sleep: Sleep = asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        self._http = httpx.AsyncClient(
            transport=transport,
            headers={"User-Agent": user_agent},
            timeout=timeout_seconds,
            follow_redirects=False,
        )
        self.max_attempts = max_attempts
        self.failure_threshold = failure_threshold
        self.backoff_base_seconds = backoff_base_seconds
        self.max_retry_after_seconds = max_retry_after_seconds
        self.clock = clock
        self.sleep = sleep
        self.rng = rng or random.Random()  # noqa: S311 - jitter, not security
        self._sources: dict[str, SourceClient] = {}

    def for_source(self, source_id: str, rate_limit: RateLimit) -> SourceClient:
        """The per-source client; repeated calls return the same state."""
        if source_id not in self._sources:
            self._sources[source_id] = SourceClient(self, source_id, rate_limit)
        return self._sources[source_id]

    async def send(self, request: httpx.Request) -> httpx.Response:
        return await self._http.send(request)

    def build_request(
        self, url: str, params: dict[str, str] | None, headers: dict[str, str] | None
    ) -> httpx.Request:
        return self._http.build_request("GET", url, params=params, headers=headers)

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()


class SourceClient:
    """HTTP access for one connector, with its own pacing, retries and breaker."""

    def __init__(self, shared: HttpClient, source_id: str, rate_limit: RateLimit) -> None:
        self._shared = shared
        self.source_id = source_id
        self._pacer = RequestPacer(source_id, rate_limit, clock=shared.clock, sleep=shared.sleep)
        self._breaker = CircuitBreaker(source_id, failure_threshold=shared.failure_threshold)

    async def get(
        self,
        url: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """GET with pacing, retries and the circuit breaker; typed errors on failure."""
        self._breaker.check()
        request = self._shared.build_request(url, params, headers)
        try:
            response = await self._attempts(request)
        except (SourceUnavailable, RateLimited):
            self._breaker.record_failure()
            raise
        self._breaker.record_success()
        return response

    async def _attempts(self, request: httpx.Request) -> httpx.Response:
        last_error: SourceUnavailable | RateLimited = SourceUnavailable(
            "no request attempted", source=self.source_id
        )
        for attempt in range(1, self._shared.max_attempts + 1):
            await self._pacer.acquire()
            try:
                response = await self._shared.send(request)
            except httpx.TransportError as exc:
                last_error = SourceUnavailable(
                    f"{type(exc).__name__} fetching {_safe(request)}", source=self.source_id
                )
                await self._backoff(attempt, request, None)
                continue
            outcome = self._classify(response, request)
            if outcome is None:
                return response
            last_error = outcome
            retry_after = outcome.retry_after if isinstance(outcome, RateLimited) else None
            if isinstance(outcome, RateLimited):
                self._refuse_long_wait(outcome)
            await self._backoff(attempt, request, retry_after)
        raise last_error

    def _classify(
        self, response: httpx.Response, request: httpx.Request
    ) -> SourceUnavailable | RateLimited | None:
        status = response.status_code
        if status in REFUSED_STATUS:
            raise SourceUnavailable(
                f"HTTP {status} from {_safe(request)}; not retrying",
                source=self.source_id,
                status_code=status,
            )
        if status == HTTP_TOO_MANY_REQUESTS:
            retry_after = parse_retry_after(response.headers.get("Retry-After"))
            return RateLimited(
                f"HTTP 429 from {_safe(request)}", source=self.source_id, retry_after=retry_after
            )
        if status in RETRYABLE_STATUS:
            return SourceUnavailable(
                f"HTTP {status} from {_safe(request)}", source=self.source_id, status_code=status
            )
        return None

    def _refuse_long_wait(self, error: RateLimited) -> None:
        wait = error.retry_after
        if wait is not None and wait > self._shared.max_retry_after_seconds:
            raise error

    async def _backoff(
        self, attempt: int, request: httpx.Request, retry_after: float | None
    ) -> None:
        if attempt >= self._shared.max_attempts:
            return
        ceiling = self._shared.backoff_base_seconds * 2 ** (attempt - 1)
        delay = max(self._shared.rng.uniform(0, ceiling), retry_after or 0.0)
        logger.warning(
            "retrying request",
            extra={
                "source": self.source_id,
                "attempt": attempt,
                "delay_s": round(delay, 3),
                "target": _safe(request),
            },
        )
        await self._shared.sleep(delay)


def _safe(request: httpx.Request) -> str:
    """Host and path only: query strings can carry API keys (T-15)."""
    parts = urlsplit(str(request.url))
    return f"{parts.netloc}{parts.path}"
