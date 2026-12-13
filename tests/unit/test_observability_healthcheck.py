"""SPEC-004 FR-17: healthcheck pings, and a failing ping never leaks the URL or fails the run."""

from __future__ import annotations

import logging

import httpx
import pytest

from odyssean.observability.healthcheck import HealthcheckPinger

URL = "https://hc.example.test/ping/abc-123-secret"


def _pinger(handler: httpx.MockTransport) -> HealthcheckPinger:
    return HealthcheckPinger(URL, transport=handler)


def test_start_success_and_fail_hit_the_conventional_paths() -> None:
    seen: list[tuple[str, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.content.decode()))
        return httpx.Response(200)

    pinger = _pinger(httpx.MockTransport(handle))
    pinger.start("r1")
    pinger.success("r1", "ok")
    pinger.fail("r1", "degraded")
    assert [path for path, _ in seen] == [
        "/ping/abc-123-secret/start",
        "/ping/abc-123-secret",
        "/ping/abc-123-secret/fail",
    ]
    assert seen[2][1] == "run r1 degraded"


def test_a_failing_ping_is_logged_without_the_url(caplog: pytest.LogCaptureFixture) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("could not reach hc.example.test/ping/abc-123-secret")

    with caplog.at_level(logging.WARNING, logger="odyssean.observability"):
        _pinger(httpx.MockTransport(refuse)).fail("r1", "failed")
    assert "healthcheck ping failed" in caplog.text
    assert "abc-123-secret" not in caplog.text
    assert caplog.records[0].error_type == "ConnectError"  # type: ignore[attr-defined]


def test_an_error_status_is_a_failed_ping_not_an_exception(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="odyssean.observability"):
        _pinger(httpx.MockTransport(lambda r: httpx.Response(404))).success("r1", "ok")
    assert caplog.records[0].error_type == "HTTPStatusError"  # type: ignore[attr-defined]
    assert "abc-123-secret" not in caplog.text


@pytest.mark.parametrize("url", [None, "", "   "])
def test_unset_url_means_no_pinger(url: str | None) -> None:
    assert HealthcheckPinger.from_url(url) is None


def test_a_non_http_url_is_refused_without_echoing_it(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="odyssean.observability"):
        assert HealthcheckPinger.from_url("ftp://secret-host/abc") is None
    assert "secret-host" not in caplog.text
    assert "not an http(s) URL" in caplog.text


def test_a_valid_url_makes_a_pinger() -> None:
    assert HealthcheckPinger.from_url(f"  {URL}/ ") is not None
