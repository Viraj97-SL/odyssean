"""FR-14 (AC-14), NFR-3, T-22: shared HTTP client with rate limit, retry and circuit breaker.

All tests use an in-memory transport and a fake clock; no network and no real sleeping.
"""

import asyncio
import gzip
import logging
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import respx

from odyssean.connectors.http.breaker import CircuitBreaker
from odyssean.connectors.http.cache import ResponseCache
from odyssean.connectors.http.client import HttpClient, SourceClient, parse_retry_after
from odyssean.domain.errors import ParseError, PolicyViolation, RateLimited, SourceUnavailable
from odyssean.domain.policy import RateLimit

URL = "https://boards.example.com/api/jobs"


class FakeTime:
    """A clock whose `sleep` advances it, so rate limiting is testable without waiting."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def _client(
    router: respx.MockRouter,
    fake: FakeTime,
    *,
    rate: RateLimit | None = None,
    **kwargs: object,
) -> SourceClient:
    shared = HttpClient(
        transport=httpx.MockTransport(router.async_handler),
        clock=fake.clock,
        sleep=fake.sleep,
        **kwargs,  # type: ignore[arg-type]
    )
    return shared.for_source("fake_source", rate or RateLimit(requests_per_minute=6000, burst=100))


@pytest.fixture
def router() -> respx.MockRouter:
    return respx.MockRouter(assert_all_called=False)


@pytest.fixture
def fake() -> FakeTime:
    return FakeTime()


async def test_sets_identifying_user_agent(router: respx.MockRouter, fake: FakeTime) -> None:
    """FR-14: every request carries the project User-Agent."""
    route = router.get(URL).respond(200, json={"jobs": []})
    client = _client(router, fake)
    await client.get(URL)
    assert route.calls.last.request.headers["user-agent"].startswith("odyssean/")


async def test_retry_after_and_rate_limit(router: respx.MockRouter, fake: FakeTime) -> None:
    """AC-14: 429 with Retry-After 2 waits at least 2s then retries."""
    route = router.get(URL).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200)]
    )
    client = _client(router, fake)
    response = await client.get(URL)
    assert response.status_code == 200
    assert route.call_count == 2
    assert max(fake.sleeps) >= 2


async def test_rate_limit_spaces_requests(router: respx.MockRouter, fake: FakeTime) -> None:
    """AC-14: no more than `requests_per_minute` requests are sent (here 60/min, burst 1)."""
    router.get(URL).respond(200)
    client = _client(router, fake, rate=RateLimit(requests_per_minute=60, burst=1))
    start = fake.now
    for _ in range(5):
        await client.get(URL)
    assert fake.now - start >= 4.0  # 5 requests at 1/s: the first is free, four wait 1s each


async def test_burst_allows_initial_requests_without_waiting(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    router.get(URL).respond(200)
    client = _client(router, fake, rate=RateLimit(requests_per_minute=60, burst=3))
    for _ in range(3):
        await client.get(URL)
    assert fake.sleeps == []


async def test_daily_quota_exhausted_raises_rate_limited(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    route = router.get(URL).respond(200)
    client = _client(
        router, fake, rate=RateLimit(requests_per_minute=6000, burst=10, daily_quota=2)
    )
    await client.get(URL)
    await client.get(URL)
    with pytest.raises(RateLimited, match="daily quota"):
        await client.get(URL)
    assert route.call_count == 2


async def test_retries_5xx_with_backoff_then_succeeds(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    """NFR-3: transient errors retry with exponential backoff and jitter."""
    route = router.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(502), httpx.Response(200)]
    )
    client = _client(router, fake)
    response = await client.get(URL)
    assert response.status_code == 200
    assert route.call_count == 3
    assert len(fake.sleeps) == 2
    assert fake.sleeps[1] > 0


async def test_retries_exhausted_raises_source_unavailable(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    route = router.get(URL).respond(503)
    client = _client(router, fake)
    with pytest.raises(SourceUnavailable) as info:
        await client.get(URL)
    assert info.value.status_code == 503
    assert info.value.source == "fake_source"
    assert route.call_count == 3  # default 3 attempts


async def test_transport_error_is_retried_then_typed(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    route = router.get(URL).mock(side_effect=httpx.ConnectError("boom"))
    client = _client(router, fake)
    with pytest.raises(SourceUnavailable, match="ConnectError"):
        await client.get(URL)
    assert route.call_count == 3


@pytest.mark.parametrize("status", [401, 403])
async def test_auth_refusals_are_not_retried(
    router: respx.MockRouter, fake: FakeTime, status: int
) -> None:
    """T-22: stop on 401 and 403 instead of hammering the source."""
    route = router.get(URL).respond(status)
    client = _client(router, fake)
    with pytest.raises(SourceUnavailable) as info:
        await client.get(URL)
    assert info.value.status_code == status
    assert route.call_count == 1


async def test_persistent_429_raises_rate_limited(router: respx.MockRouter, fake: FakeTime) -> None:
    router.get(URL).respond(429, headers={"Retry-After": "1"})
    client = _client(router, fake)
    with pytest.raises(RateLimited) as info:
        await client.get(URL)
    assert info.value.retry_after == 1


async def test_huge_retry_after_is_not_waited_out(router: respx.MockRouter, fake: FakeTime) -> None:
    """A hostile or buggy `Retry-After: 86400` must not stall the run."""
    route = router.get(URL).respond(429, headers={"Retry-After": "86400"})
    client = _client(router, fake)
    with pytest.raises(RateLimited) as info:
        await client.get(URL)
    assert route.call_count == 1
    assert info.value.retry_after == 86400
    assert fake.sleeps == []


async def test_non_retryable_4xx_is_returned_to_the_connector(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    """A 404 (for example an unknown board) is a connector decision, not a client failure."""
    router.get(URL).respond(404)
    client = _client(router, fake)
    assert (await client.get(URL)).status_code == 404


async def test_circuit_breaker(router: respx.MockRouter, fake: FakeTime) -> None:
    """NFR-3: after N consecutive failed requests the source is stopped without new requests."""
    route = router.get(URL).respond(500)
    client = _client(router, fake, failure_threshold=2)
    for _ in range(2):
        with pytest.raises(SourceUnavailable):
            await client.get(URL)
    calls_before = route.call_count
    with pytest.raises(SourceUnavailable, match="circuit"):
        await client.get(URL)
    assert route.call_count == calls_before


async def test_success_resets_circuit_breaker(router: respx.MockRouter, fake: FakeTime) -> None:
    route = router.get(URL).mock(
        side_effect=[httpx.Response(500)] * 3 + [httpx.Response(200)] + [httpx.Response(500)] * 3
    )
    client = _client(router, fake, failure_threshold=2)
    with pytest.raises(SourceUnavailable):
        await client.get(URL)
    assert (await client.get(URL)).status_code == 200
    with pytest.raises(SourceUnavailable, match="HTTP 500"):  # not "circuit open"
        await client.get(URL)
    assert route.call_count == 7


async def test_breakers_are_per_source(router: respx.MockRouter, fake: FakeTime) -> None:
    router.get(URL).respond(500)
    shared = HttpClient(
        transport=httpx.MockTransport(router.async_handler),
        clock=fake.clock,
        sleep=fake.sleep,
        failure_threshold=1,
    )
    bad = shared.for_source("bad", RateLimit(requests_per_minute=6000, burst=10))
    good = shared.for_source("good", RateLimit(requests_per_minute=6000, burst=10))
    with pytest.raises(SourceUnavailable):
        await bad.get(URL)
    router.get("https://ok.example.com/").respond(200)
    assert (await good.get("https://ok.example.com/")).status_code == 200


async def test_logs_do_not_contain_query_strings(
    router: respx.MockRouter, fake: FakeTime, caplog: pytest.LogCaptureFixture
) -> None:
    """T-15: API keys travel in query strings for some sources; they must never be logged."""
    router.get(url__startswith=URL).mock(side_effect=[httpx.Response(503), httpx.Response(200)])
    client = _client(router, fake)
    with caplog.at_level(logging.DEBUG, logger="odyssean"):
        await client.get(URL, params={"app_key": "SUPERSECRET"})
    assert "SUPERSECRET" not in caplog.text
    assert caplog.text  # a retry was logged


def test_for_source_returns_same_state_per_source() -> None:
    shared = HttpClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    rate = RateLimit(requests_per_minute=10)
    assert shared.for_source("a", rate) is shared.for_source("a", rate)


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, None),
        ("2", 2.0),
        ("  7 ", 7.0),
        ("soon", None),
        ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0),
    ],
)
def test_parse_retry_after(header: str | None, expected: float | None) -> None:
    """Retry-After accepts delta-seconds and HTTP-dates; junk is ignored; past dates are 0."""
    assert parse_retry_after(header) == expected


def test_invalid_tunables_rejected() -> None:
    with pytest.raises(ValueError, match="max_attempts"):
        HttpClient(max_attempts=0)
    with pytest.raises(ValueError, match="failure_threshold"):
        CircuitBreaker("x", failure_threshold=0)


async def test_async_context_manager_closes_the_pool() -> None:
    async with HttpClient(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as shared:
        client = shared.for_source("s", RateLimit(requests_per_minute=60))
        assert (await client.get(URL)).status_code == 200
    with pytest.raises(RuntimeError):
        await client.get(URL)


async def test_daily_quota_resets_on_a_new_day(router: respx.MockRouter, fake: FakeTime) -> None:
    router.get(URL).respond(200)
    client = _client(
        router, fake, rate=RateLimit(requests_per_minute=6000, burst=10, daily_quota=1)
    )
    await client.get(URL)
    pacer = client._pacer
    pacer._quota_day = pacer._quota_day - timedelta(days=1)
    assert (await client.get(URL)).status_code == 200


# --- T14: conditional requests, size and time limits, declared hosts -----------------------


def _shared(router: respx.MockRouter, fake: FakeTime, **kwargs: object) -> HttpClient:
    return HttpClient(
        transport=httpx.MockTransport(router.async_handler),
        clock=fake.clock,
        sleep=fake.sleep,
        **kwargs,  # type: ignore[arg-type]
    )


FAST = RateLimit(requests_per_minute=6000, burst=100)


async def test_conditional_get(router: respx.MockRouter, fake: FakeTime) -> None:
    """FR-14: a validator from the first response is replayed; 304 serves the cached body."""
    route = router.get(URL).mock(
        side_effect=[
            httpx.Response(
                200,
                content=b'{"jobs": [1]}',
                headers={"ETag": '"v1"', "Last-Modified": "Wed, 01 Jan 2026 00:00:00 GMT"},
            ),
            httpx.Response(304, headers={"ETag": '"v1"'}),
        ]
    )
    client = _shared(router, fake).for_source("fake_source", FAST)
    first = await client.get(URL)
    second = await client.get(URL)
    sent = route.calls.last.request.headers
    assert sent["if-none-match"] == '"v1"'
    assert sent["if-modified-since"] == "Wed, 01 Jan 2026 00:00:00 GMT"
    assert "if-none-match" not in route.calls[0].request.headers
    assert second.status_code == 200
    assert second.content == first.content == b'{"jobs": [1]}'
    assert second.extensions["odyssean_cache"] == "revalidated"


async def test_changed_response_replaces_cache(router: respx.MockRouter, fake: FakeTime) -> None:
    """FR-14: a fresh 200 updates the stored validator and body."""
    route = router.get(URL).mock(
        side_effect=[
            httpx.Response(200, content=b"old", headers={"ETag": '"v1"'}),
            httpx.Response(200, content=b"new", headers={"ETag": '"v2"'}),
            httpx.Response(304),
        ]
    )
    client = _shared(router, fake).for_source("fake_source", FAST)
    await client.get(URL)
    await client.get(URL)
    third = await client.get(URL)
    assert route.calls.last.request.headers["if-none-match"] == '"v2"'
    assert third.content == b"new"


async def test_no_validators_means_no_caching(router: respx.MockRouter, fake: FakeTime) -> None:
    route = router.get(URL).respond(200, content=b"x")
    client = _shared(router, fake).for_source("fake_source", FAST)
    await client.get(URL)
    await client.get(URL)
    assert "if-none-match" not in route.calls.last.request.headers


async def test_cache_is_keyed_by_query_and_skipped_with_auth(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    """Different params are different entries; authorised requests are never cached."""
    route = router.get(URL).respond(200, content=b"x", headers={"ETag": '"v1"'})
    client = _shared(router, fake).for_source("fake_source", FAST)
    await client.get(URL, params={"page": "1"})
    await client.get(URL, params={"page": "2"})
    assert "if-none-match" not in route.calls.last.request.headers
    await client.get(URL, headers={"Authorization": "Bearer t"})
    await client.get(URL, headers={"Authorization": "Bearer t"})
    assert "if-none-match" not in route.calls.last.request.headers


async def test_cache_persists_on_disk(
    router: respx.MockRouter, fake: FakeTime, tmp_path: Path
) -> None:
    """FR-14: with a cache directory, a later run revalidates against the stored entry."""
    route = router.get(URL).mock(
        side_effect=[
            httpx.Response(200, content=b"body", headers={"ETag": '"v1"'}),
            httpx.Response(304),
        ]
    )
    first = _shared(router, fake, cache=ResponseCache(tmp_path)).for_source("fake_source", FAST)
    await first.get(URL)
    second = _shared(router, fake, cache=ResponseCache(tmp_path)).for_source("fake_source", FAST)
    response = await second.get(URL)
    assert route.calls.last.request.headers["if-none-match"] == '"v1"'
    assert response.content == b"body"
    assert all(URL not in path.name for path in tmp_path.iterdir())


async def test_corrupt_disk_cache_entry_is_ignored(
    router: respx.MockRouter, fake: FakeTime, tmp_path: Path
) -> None:
    route = router.get(URL).respond(200, content=b"fresh", headers={"ETag": '"v1"'})
    cache = ResponseCache(tmp_path)
    client = _shared(router, fake, cache=cache).for_source("fake_source", FAST)
    await client.get(URL)
    for path in tmp_path.iterdir():
        path.write_bytes(b"not json")
    again = _shared(router, fake, cache=ResponseCache(tmp_path)).for_source("fake_source", FAST)
    response = await again.get(URL)
    assert response.content == b"fresh"
    assert "if-none-match" not in route.calls.last.request.headers


async def test_size_limit(router: respx.MockRouter, fake: FakeTime) -> None:
    """T-07: a body over the limit is refused with ParseError, not read into memory."""
    router.get(URL).respond(200, content=b"x" * 2048)
    client = _shared(router, fake, max_response_bytes=1024).for_source("fake_source", FAST)
    with pytest.raises(ParseError, match="1024"):
        await client.get(URL)


async def test_size_limit_applies_to_declared_length(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    router.get(URL).respond(200, content=b"x", headers={"Content-Length": "999999"})
    client = _shared(router, fake, max_response_bytes=1024).for_source("fake_source", FAST)
    with pytest.raises(ParseError):
        await client.get(URL)


async def test_size_limit_applies_after_decompression(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    """T-07: a small compressed body that inflates past the limit is refused (zip bomb)."""
    bomb = gzip.compress(b"a" * 1_000_000)
    router.get(URL).respond(200, content=bomb, headers={"Content-Encoding": "gzip"})
    client = _shared(router, fake, max_response_bytes=10_000).for_source("fake_source", FAST)
    with pytest.raises(ParseError):
        await client.get(URL)


async def test_body_within_limit_is_returned_decoded(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    router.get(URL).respond(
        200, content=gzip.compress(b'{"ok": true}'), headers={"Content-Encoding": "gzip"}
    )
    client = _shared(router, fake).for_source("fake_source", FAST)
    response = await client.get(URL)
    assert response.json() == {"ok": True}


async def test_slow_response_hits_time_limit(router: respx.MockRouter, fake: FakeTime) -> None:
    """T-07: a response that never finishes is cut off and retried, then typed."""

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200)

    router.get(URL).mock(side_effect=slow)
    client = _shared(router, fake, total_timeout_seconds=0.05).for_source("fake_source", FAST)
    with pytest.raises(SourceUnavailable, match="timed out"):
        await client.get(URL)


async def test_undeclared_host_blocked(router: respx.MockRouter, fake: FakeTime) -> None:
    """T-25: a request to a host the connector did not declare is refused before sending."""
    route = router.get(URL).respond(200)
    client = _shared(router, fake).for_source(
        "fake_source", FAST, allowed_hosts=["other.example.com"]
    )
    with pytest.raises(PolicyViolation, match=r"boards\.example\.com"):
        await client.get(URL)
    assert route.call_count == 0


async def test_declared_host_allowed_and_not_counted_by_breaker(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    router.get(URL).respond(200)
    shared = _shared(router, fake, failure_threshold=1)
    client = shared.for_source("fake_source", FAST, allowed_hosts=["Boards.Example.com"])
    await client.get(URL)
    with pytest.raises(PolicyViolation):
        await client.get("https://evil.example.net/x")
    assert (await client.get(URL)).status_code == 200


async def test_redirect_to_other_host_is_not_followed(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    """T-25: redirects are returned to the connector, never followed off-host."""
    router.get(URL).respond(302, headers={"Location": "https://evil.example.net/"})
    client = _shared(router, fake).for_source(
        "fake_source", FAST, allowed_hosts=["boards.example.com"]
    )
    assert (await client.get(URL)).status_code == 302


# --- T15: robots.txt for HTML/RSS sources -------------------------------------------------

PAGE = "https://careers.example.com/jobs/ml-engineer"
ROBOTS = "https://careers.example.com/robots.txt"


def _html_client(router: respx.MockRouter, fake: FakeTime, *, checks: bool = True) -> SourceClient:
    return _shared(router, fake).for_source("fake_html", FAST, checks_robots_txt=checks)


async def test_robots_disallow(router: respx.MockRouter, fake: FakeTime) -> None:
    """AC-14: a path disallowed by robots.txt is never fetched; PolicyViolation is raised."""
    router.get(ROBOTS).respond(200, text="User-agent: *\nDisallow: /jobs/\n")
    page = router.get(PAGE).respond(200)
    client = _html_client(router, fake)
    with pytest.raises(PolicyViolation, match=r"robots\.txt"):
        await client.get(PAGE)
    assert page.call_count == 0


async def test_robots_allow_and_single_fetch_per_host(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    """FR-14: allowed paths are fetched; robots.txt is read once per host per run."""
    robots = router.get(ROBOTS).respond(200, text="User-agent: *\nDisallow: /private/\n")
    router.get(PAGE).respond(200)
    client = _html_client(router, fake)
    await client.get(PAGE)
    await client.get(PAGE)
    assert robots.call_count == 1


async def test_robots_rule_for_our_agent_applies(router: respx.MockRouter, fake: FakeTime) -> None:
    router.get(ROBOTS).respond(200, text="User-agent: odyssean\nDisallow: /\n")
    page = router.get(PAGE).respond(200)
    with pytest.raises(PolicyViolation):
        await _html_client(router, fake).get(PAGE)
    assert page.call_count == 0


async def test_missing_robots_allows_everything(router: respx.MockRouter, fake: FakeTime) -> None:
    router.get(ROBOTS).respond(404)
    router.get(PAGE).respond(200)
    assert (await _html_client(router, fake).get(PAGE)).status_code == 200


async def test_unreachable_robots_blocks_the_fetch(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    """RFC 9309: when robots.txt cannot be read, do not crawl (typed as SourceUnavailable)."""
    router.get(ROBOTS).respond(503)
    page = router.get(PAGE).respond(200)
    with pytest.raises(SourceUnavailable):
        await _html_client(router, fake).get(PAGE)
    assert page.call_count == 0


async def test_api_sources_do_not_read_robots(router: respx.MockRouter, fake: FakeTime) -> None:
    robots = router.get(ROBOTS).respond(200, text="User-agent: *\nDisallow: /\n")
    router.get(PAGE).respond(200)
    await _html_client(router, fake, checks=False).get(PAGE)
    assert robots.call_count == 0


async def test_robots_fetch_respects_declared_hosts(
    router: respx.MockRouter, fake: FakeTime
) -> None:
    router.get(PAGE).respond(200)
    client = _shared(router, fake).for_source(
        "fake_html", FAST, checks_robots_txt=True, allowed_hosts=["other.example.com"]
    )
    with pytest.raises(PolicyViolation, match="not declared"):
        await client.get(PAGE)


async def test_per_source_size_limit_override(router: respx.MockRouter, fake: FakeTime) -> None:
    """T-07, T36: a source may declare a larger (or smaller) cap than the shared default."""
    router.get(URL).respond(200, content=b"x" * 2048)
    shared = _shared(router, fake, max_response_bytes=1024)
    roomy = shared.for_source("roomy_source", FAST, max_response_bytes=4096)
    strict = shared.for_source("strict_source", FAST)
    assert (await roomy.get(URL)).content == b"x" * 2048
    with pytest.raises(ParseError):
        await strict.get(URL)
