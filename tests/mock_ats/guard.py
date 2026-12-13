"""Network-guard helpers: the test harness may only ever talk to localhost (FR-32, AC-32)."""

from __future__ import annotations

from urllib.parse import urlsplit

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# Hosts no test may ever navigate to, whatever else the guard decides.
REAL_ATS_SUFFIXES = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "linkedin.com",
    "indeed.com",
    "workable.com",
    "smartrecruiters.com",
    "myworkdayjobs.com",
)


class NonLocalRequestError(AssertionError):
    """Raised when a test tries to reach a host that is not localhost."""


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def is_localhost_url(url: str) -> bool:
    """True for http(s) URLs whose host is exactly a loopback name."""
    parts = urlsplit(url)
    return parts.scheme in {"http", "https"} and _host(url) in LOCAL_HOSTS


def is_real_ats_url(url: str) -> bool:
    """True when the host is, or is a subdomain of, a real ATS or job-board domain."""
    host = _host(url)
    return any(host == s or host.endswith("." + s) for s in REAL_ATS_SUFFIXES)


def assert_localhost_only(url: str) -> None:
    """Fail the test if ``url`` is not a localhost URL (use from request-routing hooks)."""
    if is_real_ats_url(url):
        raise NonLocalRequestError(f"test attempted a real ATS or job-board URL: {url}")
    if not is_localhost_url(url):
        raise NonLocalRequestError(f"test attempted a non-localhost request: {url}")
