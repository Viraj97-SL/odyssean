"""Shared harness for assisted-apply browser tests: localhost mock ATS, headless Chromium, and a
"human" who fills required fields and clicks Submit (the tool itself never does, FR-4, FR-32).

Fixtures are named `server` and `page`; test modules import `ats_server` and `ats_page`.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from mock_ats import MockAtsServer
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.launch import build_launch_spec
from odyssean.apply.profile_dir import ProfileFactory

playwright_api = pytest.importorskip("playwright.sync_api")

REQUIRED_VALUES = {"text": "Ada", "email": "ada@example.org", "textarea": "Because."}


@pytest.fixture(scope="module", name="server")
def ats_server() -> Iterator[MockAtsServer]:
    with MockAtsServer() as running:
        yield running


@pytest.fixture(scope="module", name="page")
def ats_page(server: MockAtsServer, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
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


def human_fill_required(page: Any, server: MockAtsServer, group: str, form: str, cv: Path) -> None:
    """Fill every required text, email, textarea and file field of a simple mock form."""
    for field in server._server.truth(group, form).fields:
        if not field.required:
            continue
        selector = f'[name="{field.name}"]'
        if field.control == "file":
            page.set_input_files(selector, str(cv))
        else:
            page.fill(selector, REQUIRED_VALUES[field.control])


def human_click_submit(page: Any, *, validate: bool = True) -> None:
    """The harness plays the human: click the submit button and wait for the page to settle.

    `validate=False` switches off the browser's own required-field check so that the server's
    validation page can be exercised.
    """
    if not validate:
        page.eval_on_selector("form", "f => { f.noValidate = true; }")
    with page.expect_navigation():
        page.click("button[type=submit], input[type=submit]")


def page_text(page: Any) -> str:
    return str(page.inner_text("body"))
