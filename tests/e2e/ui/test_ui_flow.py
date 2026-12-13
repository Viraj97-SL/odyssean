"""FR-30 (AC-30; NFR-7): the local UI end to end in a real headless Chromium, localhost only.

A synthetic CV is uploaded, the profile edited, a match run, a job saved and dismissed, the
job page and the privacy page opened. Three properties are proved in the browser itself:
(a) htmx runs under the CSP (no violation, a real swap), (b) no request leaves the loopback
host, (c) a state-changing request without a valid CSRF token is refused.
"""

import os
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from cvgen.generate import write_persona

from match_seed import seed_jobs
from odyssean.config.settings import Settings, UISettings
from odyssean.metrics.personas import PERSONAS
from odyssean.services.cv import add_cv_file, show_profile
from odyssean.ui.app import create_app

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

CSP_MARKERS = ("content security policy", "content-security-policy", "refused to")
SEEDED_JOB = "j-match"


@contextmanager
def live_server(settings: Settings) -> Iterator[str]:
    import uvicorn

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    app = create_app(UISettings(port=port), app_settings=settings)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        thread.join(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(5)


class Watch:
    """Everything the browser did that matters: console problems and every request URL."""

    def __init__(self, origin: str) -> None:
        self.origin = urlsplit(origin).netloc
        self.problems: list[str] = []
        self.urls: list[str] = []
        self.offsite: list[str] = []

    def route(self, route: Any) -> None:
        url = route.request.url
        self.urls.append(url)
        if urlsplit(url).netloc != self.origin and not url.startswith(("data:", "blob:")):
            self.offsite.append(url)
            route.abort()
        else:
            route.continue_()

    def console(self, message: Any) -> None:
        if message.type in ("error", "warning"):
            self.problems.append(f"{message.type}: {message.text}")


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    return Settings(_env_file=None, data_dir=tmp_path / "data")


@pytest.fixture
def cv_file(tmp_path: Path) -> Path:
    return write_persona(PERSONAS[0], tmp_path / "persona").pdf


@pytest.fixture
def browser_page(settings: Settings) -> Iterator[tuple[Any, str, Watch]]:
    playwright_api = pytest.importorskip("playwright.sync_api")
    with live_server(settings) as base_url, playwright_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except playwright_api.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium not installed: run `playwright install chromium`")
            raise
        try:
            context = browser.new_context()
            watch = Watch(base_url)
            context.route("**/*", watch.route)
            page = context.new_page()
            page.on("console", watch.console)
            page.on("pageerror", lambda exc: watch.problems.append(f"pageerror: {exc}"))
            yield page, base_url, watch
        finally:
            browser.close()


def _upload_and_edit(page: Any, base: str, cv_file: Path) -> None:
    page.goto(base + "/cv")
    page.set_input_files("#cv-file", str(cv_file))
    page.get_by_role("button", name="Upload and parse").click()
    page.wait_for_selector("#report-heading")
    assert page.get_by_role("heading", name="Parse report").is_visible()
    assert page.get_by_text("Fields extracted").is_visible()
    page.goto(base + "/profile")
    page.get_by_label("Add a skill").fill("Synthetic Skill Zed")
    page.get_by_role("button", name="Add skill").click()
    page.wait_for_selector("text=Synthetic Skill Zed")
    page.get_by_label("Locations (comma separated)").fill("London")
    page.get_by_role("button", name="Save preferences").click()
    page.wait_for_selector("text=Your profile")
    assert page.get_by_label("Locations (comma separated)").input_value() == "London"


def test_ui_flow_in_a_real_browser(
    browser_page: tuple[Any, str, Watch], settings: Settings, cv_file: Path
) -> None:
    """AC-30: upload, edit, match, save, dismiss, job detail and privacy work in Chromium."""
    page, base, watch = browser_page
    _upload_and_edit(page, base, cv_file)
    _, profile = show_profile(settings)
    seed_jobs(settings, [s.skill for s in profile.skills[:3]], seen_at=datetime.now(UTC))

    page.goto(base + "/matches")
    page.get_by_role("button", name="Run matching now").click()
    page.wait_for_selector("ol.ranked")
    assert page.locator("ol.ranked li").count() >= 1
    assert page.locator("ol.ranked li h3 a").first.inner_text().startswith("Engineer")

    page.get_by_role("button", name="Save Engineer j-match").click()
    page.wait_for_url("**notice=marked_saved")
    assert page.locator("ol.ranked .tag:text('saved')").is_visible()
    page.get_by_role("button", name="Dismiss Engineer j-match").click()
    page.wait_for_url("**notice=marked_dismissed")
    assert page.get_by_role("link", name="Engineer j-match at Acme").count() == 0
    page.select_option("#match-view", "dismissed")
    page.get_by_role("button", name="Apply").click()
    assert page.locator("ol.ranked .tag:text('dismissed')").is_visible()

    page.goto(f"{base}/jobs/{SEEDED_JOB}")
    assert page.get_by_role("heading", level=1).inner_text().startswith("Engineer j-match")
    assert page.get_by_role("heading", name="Matched skills").is_visible()

    page.goto(base + "/privacy")
    assert page.get_by_role("heading", name="Privacy and consent").is_visible()
    page.get_by_role("link", name="Review consent text").first.click()
    assert page.get_by_role("checkbox").first.is_visible()
    assert watch.offsite == []
    assert watch.problems == []


def test_htmx_runs_under_the_csp(browser_page: tuple[Any, str, Watch]) -> None:
    """AC-30: htmx loads, makes a real request, swaps the response in, with no CSP violation."""
    page, base, watch = browser_page
    page.goto(base + "/privacy")
    assert page.evaluate("typeof window.htmx") == "object"
    assert page.evaluate("htmx.config.allowEval") is False
    before = page.locator("main h1").inner_text()
    page.evaluate(
        "() => htmx.ajax('GET', '/cv', {target: '#main', select: '#main', swap: 'innerHTML'})"
    )
    page.wait_for_selector("main h1:text('Your CV')")
    assert before != page.locator("main h1").inner_text()
    assert any(url.endswith("/static/vendor/htmx.min.js") for url in watch.urls)
    assert not [p for p in watch.problems if any(m in p.lower() for m in CSP_MARKERS)]
    assert watch.problems == []


def test_state_change_without_csrf_token_is_refused(
    browser_page: tuple[Any, str, Watch], settings: Settings, cv_file: Path
) -> None:
    """FR-31 (T-36): a POST from the page with no or a wrong token gets 403 and changes nothing."""
    add_cv_file(settings, cv_file)
    page, base, watch = browser_page
    page.goto(base + "/profile")
    post = """async ([headers, token]) => {
      const body = new URLSearchParams({label: 'Forged Skill'});
      if (token) body.set('csrf_token', token);
      const r = await fetch('/profile/skills/add', {method: 'POST', headers, body});
      return r.status;
    }"""
    refused = [
        page.evaluate(post, [{}, ""]),
        page.evaluate(post, [{"X-CSRF-Token": "forged.token"}, ""]),
        page.evaluate(post, [{}, "forged.token"]),
    ]
    assert refused == [403, 403, 403]
    page.goto(base + "/profile")
    assert page.get_by_text("Forged Skill").count() == 0
    real = page.locator("input[name=csrf_token]").first.get_attribute("value")
    assert page.evaluate(post, [{}, real]) == 200
    page.goto(base + "/profile")
    assert page.get_by_text("Forged Skill").count() >= 1
    assert watch.offsite == []
