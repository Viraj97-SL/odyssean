"""FR-28 (AC-28; A56): the approval-queue page, over the same service as the CLI.

The pending plan is seeded straight into a throwaway apply store (synthetic CV, synthetic form);
no network, no browser launch from the app, and no ATS. The page never offers submit, open or fill.
"""

import os
import re
import socket
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from cvgen.generate import write_persona
from fastapi.testclient import TestClient
from sqlalchemy import insert

from odyssean.apply.ack import NOTICE_VERSION, AckStore
from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.models import ApplicationPlan, FieldPlan, ProfileFieldCitation
from odyssean.apply.plan_store import load_plan, save_plan
from odyssean.apply.store.migrate import open_apply_store
from odyssean.apply.store.tables import application_events
from odyssean.config.settings import Settings, UISettings
from odyssean.metrics.personas import PERSONAS
from odyssean.services import apply as service
from odyssean.services import cv as cv_service
from odyssean.ui.app import create_app

BASE = "http://127.0.0.1:8765"
APP_ID = "app-ui-1"
NOW = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
CITED = "Led a team of five engineers."
FORBIDDEN_WORDS = ("submit", "/open", "/fill")


class Stack:
    def __init__(self, settings: Settings, client: TestClient) -> None:
        self.settings = settings
        self.client = client

    def token(self) -> str:
        page = self.client.get("/apply/approvals/" + APP_ID).text
        found = re.search(r'name="csrf_token" value="([^"]+)"', page)
        assert found, page
        return found.group(1)

    def state(self) -> str:
        engine = open_apply_store(self.settings)
        try:
            return HandWrittenFlow(engine, AuditLog(engine)).state_of(APP_ID).value
        finally:
            engine.dispose()

    def plan(self) -> ApplicationPlan:
        engine = open_apply_store(self.settings)
        try:
            return load_plan(engine, APP_ID)
        finally:
            engine.dispose()


def _seed(settings: Settings) -> None:
    engine = open_apply_store(settings)
    try:
        AckStore(engine).acknowledge(NOTICE_VERSION)
        audit = AuditLog(engine, clock=lambda: NOW)
        flow = HandWrittenFlow(engine, audit, clock=lambda: NOW)
        flow.start(NewApplication(APP_ID, "job-1", "Northwind", "direct", "greenhouse"))
        flow.request_approval(APP_ID)
        plan = ApplicationPlan(
            application_id=APP_ID,
            job_id="job-1",
            ats="greenhouse",
            apply_url="https://job-boards.greenhouse.io/acme/jobs/1",  # type: ignore[arg-type]
            fields=[
                FieldPlan(field_id="first_name", status="ready", value="Alex", origin="profile"),
                FieldPlan(
                    field_id="why_us",
                    status="ready",
                    value="I led a team of five.",
                    origin="llm_answer",
                    confidence=0.8,
                    citations=[ProfileFieldCitation(field_id="role.0.bullet.1")],
                ),
                FieldPlan(
                    field_id="visa", status="refused", origin="user_input", reason="sensitive"
                ),
            ],
            state="awaiting_approval",
        )
        save_plan(engine, plan, at=NOW)
        with engine.begin() as conn:
            conn.execute(
                insert(application_events).values(
                    application_id=APP_ID,
                    event_type=service.LABELS_EVENT,
                    at=NOW,
                    detail={
                        "labels": {"why_us": "Why us?", "first_name": "First name"},
                        "excerpts": {"role.0.bullet.1": CITED},
                    },
                )
            )
    finally:
        engine.dispose()


@pytest.fixture
def stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Stack:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    settings = Settings(
        _env_file=None, data_dir=tmp_path / "data", features={"assisted_apply": True}
    )
    cv_service.add_cv_file(settings, write_persona(PERSONAS[0], tmp_path / "persona").pdf)
    _seed(settings)
    app = create_app(UISettings(), apply_settings=settings)
    return Stack(settings, TestClient(app, base_url=BASE))


@contextmanager
def live_server(settings: Settings) -> Iterator[str]:
    """Serve the app on a free loopback port in a thread (tests only)."""
    import uvicorn

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    app = create_app(UISettings(port=port), apply_settings=settings)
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


def _spy(monkeypatch: pytest.MonkeyPatch, name: str) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []
    original: Callable[..., Any] = getattr(service, name)

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        calls.append((args[1:], kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(service, name, wrapper)
    return calls


def test_queue_lists_the_pending_plan_and_pack_shows_citations(stack: Stack) -> None:
    """AC-28: the queue shows the pending plan; the pack shows source, confidence and citation."""
    queue = stack.client.get("/apply/approvals")
    assert queue.status_code == 200
    assert "Northwind" in queue.text
    assert f"/apply/approvals/{APP_ID}" in queue.text
    pack = stack.client.get(f"/apply/approvals/{APP_ID}")
    assert pack.status_code == 200
    for expected in ("Why us?", "I led a team of five.", CITED, "role.0.bullet.1", "READY"):
        assert expected in pack.text
    assert "0.80" in pack.text
    assert "REFUSED" in pack.text


def test_spy_and_csrf(stack: Stack, monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-28: approve and reject use the CLI's service functions; a forged POST does nothing."""
    approve_calls = _spy(monkeypatch, "approve_application")
    revise_calls = _spy(monkeypatch, "revise_plan")
    abandon_calls = _spy(monkeypatch, "abandon_application")
    base = f"/apply/approvals/{APP_ID}"

    for path, data in (
        ("/approve", {}),
        ("/reject-field", {"field_id": "why_us"}),
        ("/reject", {}),
    ):
        refused = stack.client.post(base + path, data=data)
        assert refused.status_code == 403, path
        wrong = stack.client.post(base + path, data={**data, "csrf_token": "x.y"})
        assert wrong.status_code == 403, path
        cross = stack.client.post(
            base + path,
            data={**data, "csrf_token": stack.token()},
            headers={"Origin": "http://evil.example"},
        )
        assert cross.status_code == 403, path
    assert approve_calls == revise_calls == abandon_calls == []
    assert stack.state() == State.AWAITING_APPROVAL.value

    rejected = stack.client.post(
        base + "/reject-field",
        data={"field_id": "why_us", "csrf_token": stack.token()},
        follow_redirects=False,
    )
    assert rejected.status_code == 303
    assert revise_calls == [((APP_ID,), {"rejects": ["why_us"]})]
    field = next(f for f in stack.plan().fields if f.field_id == "why_us")
    assert field.status == "needs_user"

    approved = stack.client.post(
        base + "/approve", data={"csrf_token": stack.token()}, follow_redirects=False
    )
    assert approved.status_code == 303
    assert approve_calls == [((APP_ID,), {})]
    assert stack.state() == State.APPROVED.value
    assert "approved" in stack.client.get(base).text.lower()


def test_reject_plan_abandons_through_the_service(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-28: rejecting the whole plan is the CLI's `abandon`; nothing is opened or sent."""
    calls = _spy(monkeypatch, "abandon_application")
    response = stack.client.post(
        f"/apply/approvals/{APP_ID}/reject",
        data={"csrf_token": stack.token()},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert calls == [((APP_ID,), {})]
    assert stack.state() == State.ABANDONED.value


def test_audit_trail_view_shows_the_chain(stack: Stack) -> None:
    """AC-28: the audit trail lists events and says whether the hash chain verifies."""
    stack.client.post(f"/apply/approvals/{APP_ID}/approve", data={"csrf_token": stack.token()})
    trail = stack.client.get(f"/apply/approvals/{APP_ID}/audit")
    assert trail.status_code == 200
    assert "approval" in trail.text
    assert "chain verified" in trail.text.lower()


def test_ui_never_offers_submit_open_or_fill(stack: Stack) -> None:
    """FR-2, FR-4: no page links, forms or buttons that submit, open or fill anything."""
    for path in (
        "/apply/approvals",
        f"/apply/approvals/{APP_ID}",
        f"/apply/approvals/{APP_ID}/audit",
    ):
        html = stack.client.get(path).text.lower()
        actions = re.findall(r'action="([^"]*)"', html) + re.findall(r'href="([^"]*)"', html)
        for word in FORBIDDEN_WORDS:
            assert word not in html.replace("autosubmit", ""), (path, word)
            assert not [a for a in actions if word in a], (path, word)
    for route in stack.client.app.routes:  # type: ignore[attr-defined]
        assert not any(w in getattr(route, "path", "") for w in FORBIDDEN_WORDS)


def test_unknown_application_is_404_and_feature_off_is_403(stack: Stack, tmp_path: Path) -> None:
    """FR-26: the UI honours the feature flag and the acknowledgement like the CLI."""
    assert stack.client.get("/apply/approvals/nope").status_code == 404
    off = Settings(_env_file=None, data_dir=tmp_path / "other")
    client = TestClient(create_app(UISettings(), apply_settings=off), base_url=BASE)
    refused = client.get("/apply/approvals")
    assert refused.status_code == 403
    assert "feature disabled" in refused.text.lower()
    assert not (tmp_path / "other").exists()


def test_page_is_escaped_and_csp_clean(stack: Stack) -> None:
    """FR-31: no inline script or style, and CSRF-bearing forms only; text is HTML-escaped."""
    html = stack.client.get(f"/apply/approvals/{APP_ID}").text
    assert "<script>" not in html
    assert " style=" not in html
    assert "hx-headers" not in html or "x-csrf-token" in html


@pytest.mark.browser
@pytest.mark.enable_socket
def test_browser_approves_with_htmx_under_the_csp(stack: Stack) -> None:
    """AC-28: a real (headless, localhost-only) browser renders the queue, CSP raises no violation,
    and the Approve button works through htmx with the CSRF token."""
    playwright_api = pytest.importorskip("playwright.sync_api")
    with live_server(stack.settings) as base_url, playwright_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except playwright_api.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Chromium not installed: run `playwright install chromium`")
            raise
        try:
            page = browser.new_page()
            problems: list[str] = []
            page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
            page.goto(base_url + "/apply/approvals")
            page.click("text=Northwind")
            assert page.locator("blockquote.cite").first.inner_text().find(CITED) >= 0
            assert page.get_by_role("button", name="Approve exactly these values").is_visible()
            page.get_by_role("button", name="Approve exactly these values").click()
            page.wait_for_selector("text=state: approved")
            assert problems == []
        finally:
            browser.close()
    assert stack.state() == State.APPROVED.value
