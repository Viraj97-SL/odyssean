"""Option b: the board check reports the company name a vendor's own API states, never the slug.

Only the board-check path (`FetchContext.board_names`) sees the vendor-stated name; the stored
posting keeps the registry name (Westwatch snapshots, dedup and analytics depend on it). Vendors
whose public API states no company name report nothing. No network: recorded synthetic fixtures.
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from odyssean.connectors.ats.ashby import AshbyConnector
from odyssean.connectors.ats.base import AtsConnector
from odyssean.connectors.ats.greenhouse import GreenhouseConnector
from odyssean.connectors.ats.lever import LeverConnector
from odyssean.connectors.ats.smartrecruiters import SmartRecruitersConnector
from odyssean.connectors.ats.workable import WorkableConnector
from odyssean.connectors.base import FetchContext
from odyssean.connectors.http.client import HttpClient
from odyssean.domain.employer import Employer, make_employer_id
from odyssean.domain.raw import RawPosting

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ats"
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
REGISTRY_NAME = "Registry Name Ltd"
SLUG = "board-slug"


def _read(*parts: str) -> str:
    return FIXTURES.joinpath(*parts).read_text(encoding="utf-8")


def _smartrecruiters(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/postings"):
        return httpx.Response(200, text=_read("smartrecruiters", "postings.json"))
    detail = request.url.path.rsplit("/", 1)[1]
    return httpx.Response(200, text=_read("smartrecruiters", f"posting_{detail}.json"))


def _always(*parts: str) -> Callable[[httpx.Request], httpx.Response]:
    return lambda request: httpx.Response(200, text=_read(*parts))


CASES: dict[str, tuple[AtsConnector, Callable[[httpx.Request], httpx.Response], str | None]] = {
    "greenhouse": (
        GreenhouseConnector(),
        _always("greenhouse", "board_jobs.json"),
        "Larkspur AI",
    ),
    "workable": (
        WorkableConnector(),
        _always("workable", "widget_account.json"),
        "Tidewater Learning",
    ),
    "smartrecruiters": (SmartRecruitersConnector(), _smartrecruiters, "Cobalt Harbour Ltd"),
    "ashby": (AshbyConnector(), _always("ashby", "job_board.json"), None),
    "lever": (LeverConnector(), _always("lever", "postings.json"), None),
}


def _employer(vendor: str) -> Employer:
    return Employer(
        employer_id=make_employer_id(REGISTRY_NAME, vendor, SLUG),
        name=REGISTRY_NAME,
        ats_vendor=vendor,
        board_slug=SLUG,
    )


async def _fetch(
    vendor: str, board_names: dict[str, str] | None
) -> tuple[list[RawPosting], list[httpx.Request]]:
    connector, handler, _ = CASES[vendor]
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    shared = HttpClient(
        transport=httpx.MockTransport(recording), max_attempts=1, backoff_base_seconds=0
    )
    ctx = FetchContext(
        http=connector.build_client(shared),
        run_id="r1",
        employers=(_employer(vendor),),
        now=lambda: NOW,
        board_names=board_names,
    )
    return [p async for p in connector.fetch(ctx)], seen


@pytest.mark.parametrize("vendor", list(CASES))
async def test_board_name_is_the_vendor_stated_one_or_absent(vendor: str) -> None:
    names: dict[str, str] = {}
    postings, _ = await _fetch(vendor, names)
    assert postings
    expected = CASES[vendor][2]
    assert names == ({SLUG: expected} if expected else {})


@pytest.mark.parametrize("vendor", list(CASES))
async def test_stored_posting_company_name_stays_the_registry_name(vendor: str) -> None:
    postings, _ = await _fetch(vendor, {})
    assert {p.company_name for p in postings} == {REGISTRY_NAME}


@pytest.mark.parametrize("vendor", list(CASES))
async def test_collecting_the_name_adds_no_request(vendor: str) -> None:
    _, with_names = await _fetch(vendor, {})
    _, without = await _fetch(vendor, None)
    assert [str(r.url) for r in with_names] == [str(r.url) for r in without]


@pytest.mark.parametrize("vendor", ["greenhouse", "workable", "smartrecruiters"])
async def test_without_a_collector_nothing_is_recorded_and_postings_are_unchanged(
    vendor: str,
) -> None:
    plain, _ = await _fetch(vendor, None)
    collected, _ = await _fetch(vendor, {})
    assert [p.model_dump(exclude={"fetched_at"}) for p in plain] == [
        p.model_dump(exclude={"fetched_at"}) for p in collected
    ]


async def test_a_blank_vendor_name_is_not_reported() -> None:
    body = json.loads(_read("greenhouse", "board_jobs.json"))
    for job in body["jobs"]:
        job["company_name"] = "   "
    connector = GreenhouseConnector()
    shared = HttpClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text=json.dumps(body))),
        max_attempts=1,
        backoff_base_seconds=0,
    )
    names: dict[str, str] = {}
    ctx = FetchContext(
        http=connector.build_client(shared),
        run_id="r1",
        employers=(_employer("greenhouse"),),
        now=lambda: NOW,
        board_names=names,
    )
    assert [p async for p in connector.fetch(ctx)]
    assert names == {}


async def test_a_board_with_no_vendor_name_in_the_response_reports_none() -> None:
    body = json.loads(_read("greenhouse", "board_jobs.json"))
    for job in body["jobs"]:
        job.pop("company_name", None)
    connector = GreenhouseConnector()
    shared = HttpClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text=json.dumps(body))),
        max_attempts=1,
        backoff_base_seconds=0,
    )
    names: dict[str, str] = {}
    ctx = FetchContext(
        http=connector.build_client(shared),
        run_id="r1",
        employers=(_employer("greenhouse"),),
        now=lambda: NOW,
        board_names=names,
    )
    assert [p async for p in connector.fetch(ctx)]
    assert names == {}
