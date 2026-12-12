"""FR-14 (AC-14), NFR-3, T-22: shared HTTP client with rate limit, retry and circuit breaker.

All tests use an in-memory transport and a fake clock; no network and no real sleeping.
"""

import logging
from datetime import timedelta

import httpx
import pytest
import respx

from atalanta.connectors.http.breaker import CircuitBreaker
from atalanta.connectors.http.client import HttpClient, SourceClient, parse_retry_after
from atalanta.domain.errors import RateLimited, SourceUnavailable
from atalanta.domain.policy import RateLimit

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
    assert route.calls.last.request.headers["user-agent"].startswith("atalanta/")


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
    with caplog.at_level(logging.DEBUG, logger="atalanta"):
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
