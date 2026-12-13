"""FR-6, AC-6: the Greenhouse connector against the synthetic board payload."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from odyssean.connectors.ats.greenhouse import GreenhouseConnector
from odyssean.connectors.base import Connector, FetchContext
from odyssean.connectors.http.client import HttpClient
from odyssean.domain.employer import Employer, make_employer_id
from odyssean.domain.raw import RawPosting

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "ats" / "greenhouse"
PAYLOAD = (FIXTURE / "board_jobs.json").read_text(encoding="utf-8")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
EMPLOYER = Employer(
    employer_id=make_employer_id("Larkspur AI", "greenhouse", "larkspur"),
    name="Larkspur AI",
    ats_vendor="greenhouse",
    board_slug="larkspur",
)


def _ctx(handler: Any) -> FetchContext:
    connector = GreenhouseConnector()
    shared = HttpClient(
        transport=httpx.MockTransport(handler), max_attempts=1, backoff_base_seconds=0
    )
    return FetchContext(
        http=connector.build_client(shared), run_id="r1", employers=(EMPLOYER,), now=lambda: NOW
    )


async def _fetch(payload: str = PAYLOAD) -> tuple[list[RawPosting], list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=payload)

    ctx = _ctx(handler)
    return [p async for p in GreenhouseConnector().fetch(ctx)], seen


def test_is_a_connector_with_a_default_on_policy() -> None:
    connector = GreenhouseConnector()
    assert isinstance(connector, Connector)
    assert connector.policy.source_id == "greenhouse"
    assert connector.policy.tier.value == "default_on"


async def test_maps_every_posting_with_structured_fields() -> None:
    """AC-6: postings map to RawPosting with the vendor's fields preserved."""
    postings, _ = await _fetch()
    source = json.loads(PAYLOAD)["jobs"]
    assert [p.source_job_id for p in postings] == [str(j["id"]) for j in source]
    first = postings[0]
    assert first.source == "greenhouse"
    assert first.company_name == "Larkspur AI"
    assert first.title == source[0]["title"]
    assert first.source_url == source[0]["absolute_url"]
    assert first.location_raw == source[0]["location"]["name"]
    assert first.posted_at_raw is not None
    assert first.description is not None
    assert "<" in first.description  # HTML unescaped once
    assert first.payload["department"] == "Sales"
    assert first.payload["requisition_id"] == source[0]["requisition_id"]


async def test_location_type_metadata_becomes_the_workplace_type() -> None:
    postings, _ = await _fetch()
    assert postings[0].workplace_type_raw == "On-Site"


async def test_one_request_only_to_the_declared_host() -> None:
    """One board is one GET (content=true, no pagination); no board-name lookup."""
    _, seen = await _fetch()
    assert [str(r.url) for r in seen] == [
        "https://boards-api.greenhouse.io/v1/boards/larkspur/jobs?content=true"
    ]


async def test_no_salary_is_invented() -> None:
    postings, _ = await _fetch()
    assert all(p.salary_min is None and p.salary_max is None for p in postings)
