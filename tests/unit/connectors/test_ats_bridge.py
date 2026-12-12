"""FR-3, FR-14, T-25, T-30 (ADR-0003): the ats-scrapers bridge onto our shared HTTP client."""

import importlib.util
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from ats_scrapers.scrapers.greenhouse import GreenhouseScraper

from odyssean.connectors.ats.bridge import (
    SharedClientTransport,
    fetch_board_jobs,
    make_scraper,
)
from odyssean.connectors.http.client import DEFAULT_USER_AGENT, HttpClient, SourceClient
from odyssean.domain.errors import (
    BoardNotFound,
    ParseError,
    PolicyViolation,
    RateLimited,
    ResponseTooLarge,
    SourceUnavailable,
)
from odyssean.domain.policy import RateLimit

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ats"
GREENHOUSE_PAYLOAD = (FIXTURES / "greenhouse" / "board_jobs.json").read_text(encoding="utf-8")
HOSTS = ("boards-api.greenhouse.io",)
BOARD_URL = "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true"
Handler = Callable[[httpx.Request], httpx.Response]


def _client(handler: Handler, hosts: tuple[str, ...] | None = HOSTS) -> SourceClient:
    shared = HttpClient(
        transport=httpx.MockTransport(handler),
        max_attempts=1,
        backoff_base_seconds=0,
        max_response_bytes=2_000_000,
    )
    return shared.for_source("greenhouse", RateLimit(requests_per_minute=600), allowed_hosts=hosts)


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text=GREENHOUSE_PAYLOAD, headers={"ETag": '"v1"'})


async def _fetch(client: SourceClient) -> list[Any]:
    scraper = make_scraper(GreenhouseScraper, "acme", client, company_name="Acme")
    return await fetch_board_jobs(scraper, source="greenhouse")


async def test_requests_use_shared_client() -> None:
    """FR-14: the library's requests carry our User-Agent and go through the shared client."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.headers.get("If-None-Match") == '"v1"':
            return httpx.Response(304)
        return _ok(request)

    client = _client(handler)
    first = await _fetch(client)
    second = await _fetch(client)  # revalidated from our cache: only our client does that
    assert len(first) == len(second) == 3
    assert [r.headers["User-Agent"] for r in seen] == [DEFAULT_USER_AGENT] * 2
    assert str(seen[0].url) == BOARD_URL
    assert seen[1].headers["If-None-Match"] == '"v1"'


async def test_env_proxy_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    """T-30: ATS_SCRAPERS_PROXY, PROXY and the standard proxy variables never change routing."""
    for name in ("ATS_SCRAPERS_PROXY", "PROXY", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _ok(request)

    client = _client(handler)
    scraper = make_scraper(GreenhouseScraper, "acme", client, company_name="Acme")
    assert scraper.proxy == ""
    assert scraper.make_fetcher().proxy == ""
    assert len(await fetch_board_jobs(scraper, source="greenhouse")) == 3
    assert len(seen) == 1


async def test_undeclared_host_blocked() -> None:
    """T-25: a request to a host the connector did not declare is a PolicyViolation."""
    client = _client(_ok, hosts=("api.lever.co",))
    with pytest.raises(PolicyViolation, match="not declared"):
        await _fetch(client)


async def test_redirect_off_host_blocked() -> None:
    """T-01: the library follows redirects, but every hop is checked against the host list."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example/jobs"})

    with pytest.raises(PolicyViolation):
        await _fetch(_client(handler))


def test_bridge_refuses_a_client_without_declared_hosts() -> None:
    """T-25: the adapter always needs `allowed_hosts`; an unrestricted client is a bug."""
    with pytest.raises(ValueError, match="allowed_hosts"):
        SharedClientTransport(_client(_ok, hosts=None))


async def test_only_get_is_supported() -> None:
    transport = SharedClientTransport(_client(_ok))
    request = httpx.Request("HEAD", BOARD_URL)
    with pytest.raises(Exception, match="HEAD"):
        await transport.handle_async_request(request)


@pytest.mark.parametrize(
    ("status", "headers", "expected"),
    [
        (404, {}, BoardNotFound),
        (503, {}, SourceUnavailable),
        (403, {}, SourceUnavailable),
        (429, {"Retry-After": "1"}, RateLimited),
    ],
)
async def test_http_failures_map_to_typed_errors(
    status: int, headers: dict[str, str], expected: type[Exception]
) -> None:
    """FR-3: HTTP failures surface as our typed errors, not as library exceptions."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, headers=headers, text="{}")

    with pytest.raises(expected):
        await _fetch(_client(handler))


async def test_board_not_found_is_a_source_unavailable_with_status_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="{}")

    with pytest.raises(SourceUnavailable) as caught:
        await _fetch(_client(handler))
    assert isinstance(caught.value, BoardNotFound)
    assert caught.value.status_code == 404
    assert caught.value.source == "greenhouse"


async def test_malformed_json_maps_to_parse_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>maintenance</html>")

    with pytest.raises(ParseError):
        await _fetch(_client(handler))


async def test_unexpected_shape_maps_to_parse_error() -> None:
    """A payload the library cannot parse (missing keys) is a ParseError, not a KeyError."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=json.dumps({"jobs": [{"title": "x"}]}))

    with pytest.raises(ParseError):
        await _fetch(_client(handler))


async def test_oversized_response_maps_to_parse_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * 3_000_000)

    with pytest.raises(ResponseTooLarge, match="larger than"):
        await _fetch(_client(handler))


def _check_module() -> Any:
    path = Path(__file__).resolve().parents[3] / "scripts" / "check_no_stealth_extras.py"
    spec = importlib.util.spec_from_file_location("check_no_stealth_extras", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_no_stealth_extras_installed() -> None:
    """ADR-0003 (3), T-30: cloakbrowser and httpcloak are in neither environment nor lock."""
    problems = _check_module().find_problems()
    assert problems == []


def test_stealth_check_detects_banned_packages() -> None:
    """The guard itself works: a lock or environment containing a banned package is reported."""
    module = _check_module()
    lock = (
        '[[package]]\nname = "ats-scrapers"\nversion = "0.4.0"\n'
        'dependencies = [{ name = "playwright" }, { name = "httpx" }]\n\n'
        '[[package]]\nname = "httpcloak"\nversion = "1.0"\n'
    )
    problems = module.lock_problems(lock)
    assert any("httpcloak" in p for p in problems)
    assert any("playwright" in p for p in problems)
    assert module.lock_problems('[[package]]\nname = "httpx"\nversion = "1"\n') == []
    assert module.installed_problems({"cloakbrowser", "httpx"}) == [
        "cloakbrowser is installed (stealth tooling is banned, ADR-0003)"
    ]


def test_error_mapping_for_other_library_failures() -> None:
    """FR-3: retry exhaustion is SourceUnavailable; any other library failure is a ParseError."""
    from ats_scrapers.exceptions import ScraperError
    from ats_scrapers.fetch import RetryExhaustedError

    from odyssean.connectors.ats.bridge import map_error

    assert isinstance(map_error(RetryExhaustedError("x"), source="s"), SourceUnavailable)
    assert isinstance(map_error(ScraperError("x"), source="s"), ParseError)
    assert isinstance(map_error(KeyError("k"), source="s"), ParseError)


async def test_transport_records_failures_the_library_would_hide() -> None:
    """FR-31 (T47): refused hosts are recorded; HEAD probes and successes are not."""
    transport = SharedClientTransport(_client(_ok))
    await transport.handle_async_request(httpx.Request("GET", BOARD_URL))
    with pytest.raises(Exception, match="HEAD"):
        await transport.handle_async_request(httpx.Request("HEAD", BOARD_URL))
    assert transport.failures == []
    with pytest.raises(Exception, match="evil"):
        await transport.handle_async_request(httpx.Request("GET", "https://evil.example/x"))
    assert transport.failures == ["PolicyViolation"]
