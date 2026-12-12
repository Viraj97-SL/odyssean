"""FR-10, FR-11, FR-6, NFR-8 (A36): the Ashby adapter."""

import pytest
from adapter_checks import (
    assert_captcha_indicators_cover_hostile_pack,
    assert_contract_and_registry,
    assert_guard_blocks_submit_clicks,
    assert_submit_labels_cover_pack,
)

from odyssean.apply.adapters.ashby import AshbyAdapter
from odyssean.apply.hosts import FLOOR_HOSTS

ADAPTER = AshbyAdapter()


def test_contract_and_registry() -> None:
    """NFR-8: pack, host inside the floor, labels; the registry resolves its host."""
    assert_contract_and_registry(ADAPTER)


def test_submit_labels_cover_pack_and_guard_blocks_them() -> None:
    """FR-10: the pack's submit label is declared and ActionGuard refuses to click it."""
    assert_submit_labels_cover_pack(ADAPTER)
    assert_guard_blocks_submit_clicks(ADAPTER)


def test_captcha_indicators() -> None:
    """FR-6: the common bot-wall indicators are declared."""
    assert_captcha_indicators_cover_hostile_pack(ADAPTER)


def test_host_is_the_floor_host() -> None:
    assert ADAPTER.hosts == ("jobs.ashbyhq.com",)
    assert set(ADAPTER.hosts) <= set(FLOOR_HOSTS)


@pytest.mark.parametrize(
    "url",
    [
        "https://jobs.ashbyhq.com/acme/0a1b2c3d-1111-4222-8333-444455556666/application",
        "https://jobs.ashbyhq.com/acme/0a1b2c3d-1111-4222-8333-444455556666/application?utm_source=x#top",
    ],
)
def test_application_urls_accepted(url: str) -> None:
    """FR-10: the working-assumption URL shape (A2) parses to (org, posting id)."""
    assert ADAPTER.parse_application_url(url) == ("acme", "0a1b2c3d-1111-4222-8333-444455556666")


@pytest.mark.parametrize(
    "url",
    [
        "https://jobs.ashbyhq.com/acme",
        "https://jobs.ashbyhq.com/acme/not-a-uuid/application",
        "https://jobs.ashbyhq.com.evil.example/acme/0a1b2c3d-1111-4222-8333-444455556666/application",
        "https://user@jobs.ashbyhq.com/acme/0a1b2c3d-1111-4222-8333-444455556666/application",
        "http://jobs.ashbyhq.com/acme/0a1b2c3d-1111-4222-8333-444455556666/application",
        "https://job-boards.greenhouse.io/acme/0a1b2c3d-1111-4222-8333-444455556666/application",
    ],
)
def test_application_urls_rejected(url: str) -> None:
    assert ADAPTER.parse_application_url(url) is None


def test_schema_comes_from_the_page_only() -> None:
    """FR-10: no public API schema; field rules are the shared library; A37 owns confirmation."""
    assert ADAPTER.api_schema_supported is False
    assert ADAPTER.field_rules() == ()
    assert ADAPTER.detect_confirmation("https://jobs.ashbyhq.com/acme/thanks", "Thanks") is None
