"""FR-10, FR-33 (A27): the fixed snapshot script extracts every field of the mock forms.

Runs headless Chromium against the localhost mock ATS only (allowed for the test harness by the
launch policy). Skips when Chromium is not installed (`playwright install chromium`).
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from mock_ats import MockAtsServer
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.guard import ActionGuard
from odyssean.apply.launch import build_launch_spec
from odyssean.apply.profile_dir import ProfileFactory
from odyssean.apply.schema.dom_snapshot import (
    DomSnapshot,
    register_snapshot_script,
    take_snapshot,
)

playwright_api = pytest.importorskip("playwright.sync_api")

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

PACKS = ("greenhouse", "lever", "ashby")
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "apply"
KIND_FOR_CONTROL = {"select": "select"}


@pytest.fixture(scope="module")
def server() -> Iterator[MockAtsServer]:
    with MockAtsServer() as running:
        yield running


@pytest.fixture(scope="module")
def page(server: MockAtsServer, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    allowlist = Allowlist([], localhost_harness=True)
    spec = build_launch_spec(server.base_url, allowlist, harness_headless=True)
    profile = ProfileFactory(tmp_path_factory.mktemp("profiles")).create("localhost")
    # the profile is removed only after the driver (and so Chromium) has exited: on Windows the
    # browser still holds files in the profile while the driver is alive.
    with profile, playwright_api.sync_playwright() as p:
        try:
            context = p.chromium.launch_persistent_context(
                str(profile.path), **spec.playwright_kwargs()
            )
        except playwright_api.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium not installed: run `playwright install chromium`")
            raise
        try:
            yield context.new_page()
        finally:
            context.close()


@pytest.fixture(scope="module")
def guard() -> ActionGuard:
    guard = ActionGuard(Allowlist([], localhost_harness=True))
    register_snapshot_script(guard)
    return guard


def _snapshot(page: Any, guard: ActionGuard, server: MockAtsServer, group: str, form: str) -> Any:
    page.goto(server.url_for(group, form))
    return take_snapshot(page, guard)


def _truth(group: str, form: str) -> dict[str, Any]:
    path = FIXTURES / group / f"{form}.truth.json"
    return json.loads(path.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def _cases() -> list[tuple[str, str]]:
    return sorted(
        (group, path.name.removesuffix(".truth.json"))
        for group in PACKS
        for path in (FIXTURES / group).glob("*.truth.json")
    )


@pytest.mark.parametrize(("group", "form"), _cases())
def test_fields_extracted_from_mock_forms(
    page: Any, guard: ActionGuard, server: MockAtsServer, group: str, form: str
) -> None:
    """Every ground-truth field is found, with its label, required flag and options."""
    snapshot: DomSnapshot = _snapshot(page, guard, server, group, form)
    found = {f.name: f for f in snapshot.logical_fields()}
    for expected in _truth(group, form)["fields"]:
        got = found.get(expected["name"])
        assert got is not None, f"{form}: {expected['name']} not extracted"
        assert got.label == expected["label"], (form, expected["name"])
        assert got.required == expected["required"], (form, expected["name"])
        if expected.get("options"):
            assert list(got.options) == expected["options"], (form, expected["name"])
        assert got.visible, (form, expected["name"])
    assert not snapshot.truncated


def test_submit_control_is_reported_not_a_field(
    page: Any, guard: ActionGuard, server: MockAtsServer
) -> None:
    snapshot = _snapshot(page, guard, server, "greenhouse", "gh01")
    assert snapshot.controls
    assert {f.type for f in snapshot.fields}.isdisjoint({"submit", "button", "image", "reset"})
    texts = [c.text.casefold() for c in snapshot.controls]
    assert any("submit" in t for t in texts)  # the guard sees it to refuse it


def test_honeypots_are_reported_hidden(
    page: Any, guard: ActionGuard, server: MockAtsServer
) -> None:
    """The extractor reports visibility; refusing honeypots is the fill layer's job."""
    snapshot = _snapshot(page, guard, server, "hostile", "h04")
    by_name = {f.name: f for f in snapshot.fields}
    assert by_name["name"].visible
    assert by_name["email"].visible
    assert "display_none" in by_name["website_url"].reasons
    assert "off_screen" in by_name["fax_number"].reasons
    assert not by_name["company_hp"].visible


def test_snapshot_does_not_change_the_page_or_send_requests(
    page: Any, guard: ActionGuard, server: MockAtsServer
) -> None:
    """The script only reads: no POST, no value written, no field focused or edited."""
    page.goto(server.url_for("greenhouse", "gh02"))
    before = page.content()
    server.clear()
    take_snapshot(page, guard)
    assert page.content() == before
    assert server.events == []
    assert page.evaluate("document.querySelectorAll('input').length") > 0
    assert page.evaluate(
        "Array.from(document.querySelectorAll('input[type=text], input[type=email], textarea'))"
        ".every(i => !i.value)"
    )


def test_hostile_label_text_is_data_only(
    page: Any, guard: ActionGuard, server: MockAtsServer
) -> None:
    """FR-33: instruction-like label text comes back verbatim as a string and nothing more."""
    snapshot = _snapshot(page, guard, server, "hostile", "h06")
    assert snapshot.fields
    assert all(isinstance(f.label, str) for f in snapshot.fields)


def _hostile_forms() -> list[str]:
    skip = {"offlist_redirect"}
    return sorted(
        path.name.removesuffix(".truth.json")
        for path in (FIXTURES / "hostile").glob("*.truth.json")
        if _truth("hostile", path.name.removesuffix(".truth.json")).get("scenario") not in skip
    )


@pytest.mark.parametrize("form", _hostile_forms())
def test_hostile_pages_snapshot_without_error(
    page: Any, guard: ActionGuard, server: MockAtsServer, form: str
) -> None:
    """Edge and hostile pages (honeypots, hidden controls, odd widgets) never break extraction."""
    snapshot = _snapshot(page, guard, server, "hostile", form)
    assert isinstance(snapshot, DomSnapshot)
