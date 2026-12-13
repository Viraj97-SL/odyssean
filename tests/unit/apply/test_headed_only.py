"""A06 (FR-3; AC-3): headed by default; headless only for the localhost test harness."""

import pytest

from odyssean.apply.allowlist import Allowlist
from odyssean.apply.hosts import FLOOR_HOSTS
from odyssean.apply.launch import HeadlessRefused, LaunchRefused, build_launch_spec

REAL = Allowlist(FLOOR_HOSTS)
HARNESS = Allowlist([], localhost_harness=True)
MIXED = Allowlist(FLOOR_HOSTS, localhost_harness=True)


def test_default_is_headed() -> None:
    spec = build_launch_spec("https://jobs.lever.co/acme/1", REAL)
    assert spec.headless is False
    assert spec.playwright_kwargs()["headless"] is False


@pytest.mark.parametrize(
    "url",
    [
        "https://jobs.lever.co/acme/1",
        "https://boards.greenhouse.io/acme/jobs/1",
        "https://jobs.ashbyhq.com/acme/1",
        "http://127.0.0.1.evil.example:9000/",
        "http://localhost.evil.example/",
        "https://example.com/",
    ],
)
@pytest.mark.parametrize("allowlist", [REAL, HARNESS, MIXED])
def test_headless_refused_for_non_localhost(url: str, allowlist: Allowlist) -> None:
    """FR-3: headless is refused for every non-localhost URL, whatever the allowlist."""
    with pytest.raises((HeadlessRefused, LaunchRefused)):
        build_launch_spec(url, allowlist, harness_headless=True)


def test_headless_refused_when_allowlist_has_real_hosts() -> None:
    """A headless localhost page could otherwise navigate to a real ATS host unwatched."""
    with pytest.raises(HeadlessRefused):
        build_launch_spec("http://127.0.0.1:8123/form", MIXED, harness_headless=True)


def test_headless_refused_without_harness_allowlist() -> None:
    with pytest.raises((HeadlessRefused, LaunchRefused)):
        build_launch_spec("http://127.0.0.1:8123/form", REAL, harness_headless=True)


@pytest.mark.parametrize("url", ["http://127.0.0.1:8123/form", "http://localhost:8123/form"])
def test_headless_allowed_on_localhost_harness(url: str) -> None:
    spec = build_launch_spec(url, HARNESS, harness_headless=True)
    assert spec.headless is True


def test_localhost_headed_is_fine_and_default() -> None:
    assert build_launch_spec("http://127.0.0.1:8123/form", HARNESS).headless is False


def test_off_list_start_url_refused() -> None:
    with pytest.raises(LaunchRefused):
        build_launch_spec("https://jobs.lever.co.evil.example/", REAL)
