"""A single-document ATS board gets a larger body cap than the shared default (still bounded)."""

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from odyssean.config.settings import Settings
from odyssean.connectors.ats.ashby import AshbyConnector
from odyssean.connectors.ats.base import AtsConnector
from odyssean.connectors.ats.greenhouse import GreenhouseConnector
from odyssean.connectors.ats.lever import LeverConnector
from odyssean.connectors.ats.smartrecruiters import SmartRecruitersConnector
from odyssean.connectors.ats.workable import WorkableConnector
from odyssean.connectors.base import FetchContext
from odyssean.connectors.http.client import (
    ATS_BOARD_MAX_RESPONSE_BYTES,
    DEFAULT_MAX_RESPONSE_BYTES,
    HttpClient,
)
from odyssean.connectors.shipped import build_registry
from odyssean.domain.employer import Employer, make_employer_id
from odyssean.domain.errors import ParseError

MIB = 1024 * 1024
NOW = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)


def _employer(vendor: str) -> Employer:
    return Employer(
        employer_id=make_employer_id("big", vendor, "big"),
        name="Big",
        ats_vendor=vendor,
        board_slug="big",
    )


def _ctx(connector: AtsConnector, body: bytes) -> FetchContext:
    shared = HttpClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body)),
        max_attempts=1,
        backoff_base_seconds=0,
    )
    return FetchContext(
        http=connector.build_client(shared),
        run_id="run-1",
        employers=(_employer(connector.vendor),),
        now=lambda: NOW,
    )


def _greenhouse_board(size: int) -> bytes:
    job: dict[str, Any] = {
        "id": 1,
        "title": "ML Engineer",
        "absolute_url": "https://boards.greenhouse.io/big/jobs/1",
        "location": {"name": "London"},
        "updated_at": "2026-12-01T00:00:00Z",
        "content": "x" * size,
    }
    return json.dumps({"jobs": [job]}).encode()


def test_ats_cap_is_larger_than_the_default_but_bounded() -> None:
    assert DEFAULT_MAX_RESPONSE_BYTES == 10 * MIB
    assert ATS_BOARD_MAX_RESPONSE_BYTES == 64 * MIB


async def test_board_over_ten_mib_but_under_the_ats_cap_is_parsed() -> None:
    body = _greenhouse_board(12 * MIB)
    assert DEFAULT_MAX_RESPONSE_BYTES < len(body) < ATS_BOARD_MAX_RESPONSE_BYTES
    connector = GreenhouseConnector()
    ctx = _ctx(connector, body)
    postings = [p async for p in connector.fetch(ctx)]
    assert len(postings) == 1
    assert ctx.stats.complete is True


async def test_board_over_the_ats_cap_is_still_skipped_with_the_same_message() -> None:
    connector = GreenhouseConnector(max_response_bytes=2 * MIB)
    ctx = _ctx(connector, _greenhouse_board(3 * MIB))
    assert [p async for p in connector.fetch(ctx)] == []
    assert ctx.stats.complete is False
    assert ctx.stats.incomplete_reasons == ["response too large, board skipped: greenhouse/big"]


@pytest.mark.parametrize(
    "connector_class", [GreenhouseConnector, AshbyConnector, LeverConnector, WorkableConnector]
)
async def test_single_document_vendors_get_the_larger_cap(
    connector_class: type[AtsConnector],
) -> None:
    """An 11 MiB body is no longer skipped as too large; it reaches the parser (and fails there)."""
    connector = connector_class()
    ctx = _ctx(connector, b"x" * (11 * MIB))
    with pytest.raises(ParseError) as caught:
        _ = [p async for p in connector.fetch(ctx)]
    assert "larger than" not in str(caught.value)


async def test_paged_vendor_keeps_the_default_cap() -> None:
    connector = SmartRecruitersConnector()
    ctx = _ctx(connector, b"x" * (11 * MIB))
    assert [p async for p in connector.fetch(ctx)] == []
    assert ctx.stats.incomplete_reasons == [
        "response too large, board skipped: smartrecruiters/big"
    ]


def test_the_cap_is_set_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODYSSEAN_ATS_MAX_RESPONSE_MB", "20")
    settings = Settings()
    assert settings.ats_max_response_mb == 20
    registry = build_registry(settings)
    connector = registry.get_connector("greenhouse")
    assert isinstance(connector, GreenhouseConnector)
    assert connector.max_response_bytes == 20 * MIB


def test_settings_default_is_the_named_constant() -> None:
    assert Settings().ats_max_response_mb * MIB == ATS_BOARD_MAX_RESPONSE_BYTES
