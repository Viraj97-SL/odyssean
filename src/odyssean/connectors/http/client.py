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
- Only hosts the connector declared may be contacted (`PolicyViolation`, T-25); redirects are
  returned to the connector, never followed.
- Sources that declare `checks_robots_txt` (HTML/RSS) get robots.txt read once per host per run;
  a disallowed path raises `PolicyViolation` and is never requested. A missing robots.txt (404 and
  other plain 4xx) allows everything; one that cannot be read (5xx, 401/403, transport failure)
  blocks the fetch with the usual `SourceUnavailable`, per RFC 9309's "do not crawl".
- Responses are buffered with a size cap (checked on the decoded bytes, so a decompression bomb
  fails too; `ResponseTooLarge`, a `ParseError`) and a total time limit per attempt (T-07).
- Successful responses with an `ETag` or `Last-Modified` are cached; the next request revalidates
  with `If-None-Match` / `If-Modified-Since` and a `304` serves the stored body (`ResponseCache`).
  Requests carrying `Authorization` are never cached.
- Logs carry host, path and status only, never query strings (they may hold API keys).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Iterable
from email.utils import parsedate_to_datetime
from types import TracebackType
from typing import Final, Self
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from odyssean import __version__
from odyssean.connectors.http.breaker import CircuitBreaker
from odyssean.connectors.http.cache import CacheEntry, ResponseCache
from odyssean.connectors.http.ratelimit import Clock, RequestPacer, Sleep
from odyssean.domain.errors import PolicyViolation, RateLimited, ResponseTooLarge, SourceUnavailable
from odyssean.domain.policy import RateLimit

logger = logging.getLogger("odyssean.http")

DEFAULT_USER_AGENT: Final = f"odyssean/{__version__} (self-hosted job-market toolkit; open source)"
DEFAULT_MAX_ATTEMPTS: Final = 3
DEFAULT_FAILURE_THRESHOLD: Final = 5
DEFAULT_TIMEOUT_SECONDS: Final = 30.0
DEFAULT_BACKOFF_BASE_SECONDS: Final = 0.5
DEFAULT_MAX_RETRY_AFTER_SECONDS: Final = 120.0
DEFAULT_MAX_RESPONSE_BYTES: Final = 10 * 1024 * 1024
# Body cap for ATS vendors whose whole board is one JSON document (descriptions included); the
# biggest employers exceed the shared default. Still a memory guard. Settings: ats_max_response_mb.
ATS_BOARD_MAX_RESPONSE_BYTES: Final = 64 * 1024 * 1024
DEFAULT_TOTAL_TIMEOUT_SECONDS: Final = 60.0
CACHE_EXTENSION: Final = "odyssean_cache"
_FRAMING_HEADERS: Final = frozenset({"content-encoding", "content-length", "transfer-encoding"})
RETRYABLE_STATUS: Final = frozenset({500, 502, 503, 504})
REFUSED_STATUS: Final = frozenset({401, 403})
HTTP_TOO_MANY_REQUESTS: Final = 429
HTTP_OK: Final = 200
HTTP_NOT_MODIFIED: Final = 304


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
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        total_timeout_seconds: float = DEFAULT_TOTAL_TIMEOUT_SECONDS,
        cache: ResponseCache | None = None,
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
        self.user_agent = user_agent
        self.max_attempts = max_attempts
        self.failure_threshold = failure_threshold
        self.backoff_base_seconds = backoff_base_seconds
        self.max_retry_after_seconds = max_retry_after_seconds
        self.max_response_bytes = max_response_bytes
        self.total_timeout_seconds = total_timeout_seconds
        self.cache = cache if cache is not None else ResponseCache()
        self.clock = clock
        self.sleep = sleep
        self.rng = rng or random.Random()  # noqa: S311 - jitter, not security
        self._sources: dict[str, SourceClient] = {}

    def for_source(
        self,
        source_id: str,
        rate_limit: RateLimit,
        *,
        allowed_hosts: Iterable[str] | None = None,
        checks_robots_txt: bool = False,
        max_response_bytes: int | None = None,
    ) -> SourceClient:
        """The per-source client; repeated calls return the same state.

        `allowed_hosts` is the set of hosts the connector declared (T-25). `None` leaves hosts
        unrestricted and is meant for tests; the runner always passes the declared hosts.
        `max_response_bytes` raises (or lowers) the body cap for a source whose one file is
        legitimately larger than the shared default (the sponsor register is about 11 MB).
        """
        if source_id not in self._sources:
            hosts = None if allowed_hosts is None else frozenset(h.lower() for h in allowed_hosts)
            self._sources[source_id] = SourceClient(
                self, source_id, rate_limit, hosts, checks_robots_txt, max_response_bytes
            )
        return self._sources[source_id]

    async def send(self, request: httpx.Request, *, max_bytes: int | None = None) -> httpx.Response:
        """Send once; the body is read within the size and time limits and returned buffered."""
        async with asyncio.timeout(self.total_timeout_seconds):
            response = await self._http.send(request, stream=True)
            try:
                return await self._buffer(response, request, max_bytes)
            finally:
                await response.aclose()

    async def _buffer(
        self, response: httpx.Response, request: httpx.Request, max_bytes: int | None = None
    ) -> httpx.Response:
        limit = self.max_response_bytes if max_bytes is None else max_bytes
        declared = response.headers.get("Content-Length", "")
        if declared.isdigit() and int(declared) > limit:
            raise ResponseTooLarge(f"response larger than {limit} bytes: {_safe(request)}")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > limit:
                raise ResponseTooLarge(f"response larger than {limit} bytes: {_safe(request)}")
        headers = [
            (k, v) for k, v in response.headers.multi_items() if k.lower() not in _FRAMING_HEADERS
        ]
        return httpx.Response(
            response.status_code, headers=headers, content=bytes(body), request=request
        )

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

    def __init__(
        self,
        shared: HttpClient,
        source_id: str,
        rate_limit: RateLimit,
        allowed_hosts: frozenset[str] | None = None,
        checks_robots_txt: bool = False,
        max_response_bytes: int | None = None,
    ) -> None:
        self._shared = shared
        self._max_bytes = max_response_bytes
        self.source_id = source_id
        self._allowed_hosts = allowed_hosts
        self._checks_robots = checks_robots_txt
        self._robots: dict[str, RobotFileParser] = {}
        self._pacer = RequestPacer(source_id, rate_limit, clock=shared.clock, sleep=shared.sleep)
        self._breaker = CircuitBreaker(source_id, failure_threshold=shared.failure_threshold)

    @property
    def allowed_hosts(self) -> frozenset[str] | None:
        """The declared hosts, or None when unrestricted (tests only)."""
        return self._allowed_hosts

    async def get(
        self,
        url: str,
        *,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        """GET with pacing, retries and the circuit breaker; typed errors on failure."""
        self._check_host(url)
        if self._checks_robots:
            await self._check_robots(url)
        return await self._fetch(url, params, headers)

    async def _check_robots(self, url: str) -> None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            self._robots[origin] = await self._load_robots(origin)
        if not self._robots[origin].can_fetch(self._shared.user_agent, url):
            raise PolicyViolation(
                f"robots.txt disallows {parts.netloc}{parts.path}", source=self.source_id
            )

    async def _load_robots(self, origin: str) -> RobotFileParser:
        response = await self._fetch(f"{origin}/robots.txt", None, None)
        parser = RobotFileParser()
        if response.status_code == HTTP_OK:
            parser.parse(response.text.splitlines())
        else:  # 404 and other plain 4xx: no robots.txt, everything is allowed
            parser.parse([])
        parser.modified()  # without this can_fetch assumes nothing is allowed
        return parser

    async def _fetch(
        self, url: str, params: dict[str, str] | None, headers: dict[str, str] | None
    ) -> httpx.Response:
        self._breaker.check()
        request_headers = dict(headers or {})
        request = self._shared.build_request(url, params, request_headers)
        cacheable = "authorization" not in {name.lower() for name in request_headers}
        entry = self._shared.cache.get(str(request.url)) if cacheable else None
        if entry is not None:
            request = self._shared.build_request(
                url, params, {**_validators(entry), **request_headers}
            )
        try:
            response = await self._attempts(request)
        except (SourceUnavailable, RateLimited):
            self._breaker.record_failure()
            raise
        self._breaker.record_success()
        return self._apply_cache(request, response, entry) if cacheable else response

    def _check_host(self, url: str) -> None:
        host = (urlsplit(url).hostname or "").lower()
        if self._allowed_hosts is not None and host not in self._allowed_hosts:
            raise PolicyViolation(
                f"host {host or '(none)'} is not declared for this source", source=self.source_id
            )

    def _apply_cache(
        self, request: httpx.Request, response: httpx.Response, entry: CacheEntry | None
    ) -> httpx.Response:
        if response.status_code == HTTP_NOT_MODIFIED and entry is not None:
            headers = {"Content-Type": entry.content_type} if entry.content_type else {}
            return httpx.Response(
                200,
                headers=headers,
                content=entry.body,
                request=request,
                extensions={CACHE_EXTENSION: "revalidated"},
            )
        if response.status_code == HTTP_OK:
            fresh = CacheEntry(
                etag=response.headers.get("ETag"),
                last_modified=response.headers.get("Last-Modified"),
                content_type=response.headers.get("Content-Type"),
                body=response.content,
            )
            if fresh.has_validator:
                self._shared.cache.put(str(request.url), fresh)
        return response

    async def _attempts(self, request: httpx.Request) -> httpx.Response:
        last_error: SourceUnavailable | RateLimited = SourceUnavailable(
            "no request attempted", source=self.source_id
        )
        for attempt in range(1, self._shared.max_attempts + 1):
            await self._pacer.acquire()
            try:
                response = await self._shared.send(request, max_bytes=self._max_bytes)
            except (httpx.TransportError, TimeoutError) as exc:
                what = "timed out" if isinstance(exc, TimeoutError) else type(exc).__name__
                last_error = SourceUnavailable(
                    f"{what} fetching {_safe(request)}", source=self.source_id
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


def _validators(entry: CacheEntry) -> dict[str, str]:
    headers: dict[str, str] = {}
    if entry.etag:
        headers["If-None-Match"] = entry.etag
    if entry.last_modified:
        headers["If-Modified-Since"] = entry.last_modified
    return headers


def _safe(request: httpx.Request) -> str:
    """Host and path only: query strings can carry API keys (T-15)."""
    parts = urlsplit(str(request.url))
    return f"{parts.netloc}{parts.path}"
