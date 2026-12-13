"""FR-10, FR-11, FR-6, NFR-8 (A34): the Greenhouse adapter."""

import pytest
from adapter_checks import (
    assert_captcha_indicators_cover_hostile_pack,
    assert_contract_and_registry,
    assert_guard_blocks_submit_clicks,
    assert_submit_labels_cover_pack,
)

from odyssean.apply.adapters.greenhouse import GreenhouseAdapter
from odyssean.apply.hosts import FLOOR_HOSTS

ADAPTER = GreenhouseAdapter()


def test_contract_and_registry() -> None:
    """NFR-8: pack, hosts inside the floor, labels; the registry resolves its hosts."""
    assert_contract_and_registry(ADAPTER)


def test_submit_labels_cover_pack_and_guard_blocks_them() -> None:
    """FR-10: the pack's submit label is declared and ActionGuard refuses to click it."""
    assert_submit_labels_cover_pack(ADAPTER)
    assert_guard_blocks_submit_clicks(ADAPTER)


def test_captcha_indicators() -> None:
    """FR-6: the common bot-wall indicators are declared."""
    assert_captcha_indicators_cover_hostile_pack(ADAPTER)


def test_hosts_are_the_floor_greenhouse_hosts() -> None:
    assert set(ADAPTER.hosts) <= set(FLOOR_HOSTS)
    assert "job-boards.greenhouse.io" in ADAPTER.hosts


@pytest.mark.parametrize(
    "url",
    [
        "https://job-boards.greenhouse.io/acme/jobs/4012345",
        "https://boards.greenhouse.io/acme/jobs/4012345?gh_src=x#app",
    ],
)
def test_application_urls_accepted(url: str) -> None:
    """FR-10: the working-assumption URL shape (A2) parses to (board, job id)."""
    assert ADAPTER.parse_application_url(url) == ("acme", "4012345")


@pytest.mark.parametrize(
    "url",
    [
        "https://job-boards.greenhouse.io/acme",
        "https://job-boards.greenhouse.io/acme/jobs/abc",
        "https://job-boards.greenhouse.io.evil.example/acme/jobs/1",
        "https://user@job-boards.greenhouse.io/acme/jobs/1",
        "http://job-boards.greenhouse.io/acme/jobs/1",
        "https://jobs.lever.co/acme/jobs/1",
        "https://job-boards.greenhouse.io/ac me/jobs/1",
    ],
)
def test_application_urls_rejected(url: str) -> None:
    assert ADAPTER.parse_application_url(url) is None


def test_questions_api_url_from_application_url() -> None:
    """FR-10: the `questions=true` schema source is derived from the page URL, never the reverse."""
    url = "https://job-boards.greenhouse.io/acme/jobs/4012345"
    assert ADAPTER.questions_api_url(url) == (
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs/4012345"
    )
    assert ADAPTER.questions_api_url("https://job-boards.greenhouse.io/acme") is None
    assert ADAPTER.api_schema_supported is True


def test_no_extra_rules_and_inert_confirmation() -> None:
    """The shared rules already map every scalar field of the pack (A31); A37 owns detection."""
    assert ADAPTER.field_rules() == ()
    url = "https://job-boards.greenhouse.io/acme/confirmation"
    assert ADAPTER.detect_confirmation(url, "") is None
