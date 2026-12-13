"""AC-32 / FR-32: the test harness may only reach localhost; real ATS URLs always fail."""

import httpx
import pytest
from pytest_socket import SocketConnectBlockedError

from mock_ats import (
    MockAtsServer,
    NonLocalRequestError,
    assert_localhost_only,
    is_localhost_url,
    is_real_ats_url,
)


def test_non_localhost_request_fails_test() -> None:
    """AC-32: an actual request to a non-local address is blocked by the socket guard."""
    with (
        pytest.warns(UserWarning, match="tried to use socket"),
        pytest.raises(SocketConnectBlockedError),
    ):
        httpx.get("http://192.0.2.1/apply", timeout=1)


def test_mock_server_is_reachable_on_loopback_only(mock_ats: MockAtsServer) -> None:
    """AC-32: the mock server binds loopback and answers there."""
    assert mock_ats.base_url.startswith("http://127.0.0.1:")
    assert httpx.get(mock_ats.url_for("demo", "f1")).status_code == 200


@pytest.mark.parametrize(
    "url",
    [
        "https://boards.greenhouse.io/acme/jobs/1",
        "https://jobs.lever.co/acme/abc",
        "https://jobs.ashbyhq.com/acme/abc",
        "https://www.linkedin.com/jobs/view/1",
        "https://uk.indeed.com/viewjob?jk=1",
    ],
)
def test_real_ats_urls_are_refused(url: str) -> None:
    """AC-32: a browser launch or navigation at a real ATS URL fails the test."""
    assert is_real_ats_url(url)
    with pytest.raises(NonLocalRequestError, match="real ATS"):
        assert_localhost_only(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://offlist.invalid/apply",
        "http://127.0.0.1.evil.example/",
        "http://localhost.evil.example/",
        "ftp://127.0.0.1/x",
        "file:///etc/passwd",
    ],
)
def test_non_local_lookalikes_are_refused(url: str) -> None:
    """AC-32: lookalike hosts and non-http schemes are not localhost."""
    assert not is_localhost_url(url)
    with pytest.raises(NonLocalRequestError):
        assert_localhost_only(url)


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:8123/a", "http://localhost:9/x", "http://[::1]:1/"]
)
def test_loopback_urls_pass(url: str) -> None:
    """AC-32: loopback http URLs pass the guard."""
    assert_localhost_only(url)
