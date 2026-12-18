"""Option b: the board check reports the vendor-stated company name, and acceptance judges it.

A vendor whose public API states no company name falls back to the board slug, marked
`name_source="slug"`, so Ashby and Lever boards stay usable. No network: mocked transports.
"""

from pathlib import Path

import httpx

from discovery_helpers import LONDON, NOW, default_registry, greenhouse_payload
from odyssean.agents.discovery_acceptance import judge
from odyssean.agents.discovery_verify import BoardCheck, SourcesCheckVerifier
from odyssean.connectors.http.client import HttpClient

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "ats"


def _verifier(handler: httpx.MockTransport) -> SourcesCheckVerifier:
    http = HttpClient(transport=handler, max_attempts=1, backoff_base_seconds=0)
    return SourcesCheckVerifier(default_registry(), http, now=lambda: NOW)


def _serving(text: str) -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(200, text=text))


async def _check(vendor: str, slug: str, text: str) -> BoardCheck:
    return await _verifier(_serving(text)).verify(vendor, slug)


async def test_greenhouse_reports_the_stated_name_not_the_slug() -> None:
    body = greenhouse_payload([LONDON], company_name="Larkspur AI")
    check = await _check("greenhouse", "lk", body)
    assert (check.status, check.reported_name, check.name_source) == ("ok", "Larkspur AI", "vendor")


async def test_workable_reports_the_widget_account_name() -> None:
    body = (FIXTURES / "workable" / "widget_account.json").read_text(encoding="utf-8")
    check = await _check("workable", "tw", body)
    assert check.reported_name == "Tidewater Learning"


async def test_vendors_that_state_no_name_fall_back_to_the_slug_marked_as_such() -> None:
    lever = (FIXTURES / "lever" / "postings.json").read_text(encoding="utf-8")
    ashby = (FIXTURES / "ashby" / "job_board.json").read_text(encoding="utf-8")
    bare = greenhouse_payload([LONDON])
    checks = [
        await _check("lever", "marlowe", lever),
        await _check("ashby", "quillbrook", ashby),
        await _check("greenhouse", "larkspur", bare),
    ]
    assert [c.status for c in checks] == ["ok", "ok", "ok"]
    assert [c.reported_name for c in checks] == ["marlowe", "quillbrook", "larkspur"]
    assert [c.name_source for c in checks] == ["slug", "slug", "slug"]


async def test_acceptance_with_a_matching_vendor_name_even_when_the_slug_differs() -> None:
    check = await _check(
        "greenhouse", "lk", greenhouse_payload([LONDON], company_name="Larkspur AI")
    )
    assert judge(check, "Larkspur AI").accepted


async def test_acceptance_rejects_a_vendor_name_that_differs_from_the_proposed_one() -> None:
    check = await _check(
        "greenhouse", "larkspur", greenhouse_payload([LONDON], company_name="Acme")
    )
    verdict = judge(check, "Larkspur AI")  # the slug alone would have matched
    assert (verdict.accepted, verdict.reason) == (False, "name_mismatch")


async def test_acceptance_falls_back_to_the_slug_when_the_vendor_states_no_name() -> None:
    check = await _check("greenhouse", "larkspur", greenhouse_payload([LONDON]))
    assert judge(check, "Larkspur AI").accepted
    other = await _check("greenhouse", "acme", greenhouse_payload([LONDON]))
    assert (judge(other, "Larkspur AI").accepted, judge(other, "Larkspur AI").reason) == (
        False, "name_mismatch",
    )  # fmt: skip


def test_the_agent_is_told_which_kind_of_name_it_got() -> None:
    from odyssean.agents.discovery_tools import board_check_text

    vendor = BoardCheck(
        ats_vendor="greenhouse", board_slug="lk", status="ok", postings=1,
        reported_name="Larkspur AI", name_source="vendor",
    )  # fmt: skip
    slug = vendor.model_copy(update={"reported_name": "lk", "name_source": "slug"})
    assert "(stated by the vendor)" in board_check_text(vendor)
    assert "(board slug; the vendor states no name)" in board_check_text(slug)
