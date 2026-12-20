"""FR-28 (AC-28; A56): the approval-queue page, over the same service as the CLI.

The pending plan is seeded straight into a throwaway apply store (synthetic CV, synthetic form);
no network, no browser launch from the tests, and no ATS. SPEC-006 FR-1 to FR-5 add the notice,
plan, edit, open and fill, mark submitted and outcome to the UI; no page submits an application.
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
from sqlalchemy import insert, update

from odyssean.apply.ack import NOTICE_VERSION, AckStore
from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.models import ApplicationPlan, FieldPlan, ProfileFieldCitation
from odyssean.apply.plan_store import load_plan, save_plan
from odyssean.apply.store.migrate import open_apply_store
from odyssean.apply.store.tables import application_events, applications
from odyssean.config.settings import Settings, UISettings
from odyssean.metrics.personas import PERSONAS
from odyssean.services import apply as service
from odyssean.services import cv as cv_service
from odyssean.ui.app import create_app

BASE = "http://127.0.0.1:8765"
APP_ID = "app-ui-1"
NOW = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
CITED = "Led a team of five engineers."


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
            apply_url="https://job-boards.greenhouse.io/acme/jobs/1",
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
    app = create_app(UISettings(), app_settings=settings)
    return Stack(settings, TestClient(app, base_url=BASE))


@contextmanager
def live_server(settings: Settings) -> Iterator[str]:
    """Serve the app on a free loopback port in a thread (tests only)."""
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


def test_ui_never_offers_to_submit_the_application(stack: Stack) -> None:
    """SPEC-003 FR-2 as amended by SPEC-006 3.1: the UI may open and fill, but no page, form or
    route sends an application. (The earlier test also forbade open and fill; SPEC-006 FR-4 allows
    them, so that part of the rule is gone. `mark-submitted` records the user's word only.)"""
    for path in (
        "/apply/approvals",
        f"/apply/approvals/{APP_ID}",
        f"/apply/approvals/{APP_ID}/audit",
        "/apply/notice",
    ):
        html = stack.client.get(path).text.lower()
        actions = re.findall(r'action="([^"]*)"', html) + re.findall(r'href="([^"]*)"', html)
        assert not [a for a in actions if a.rstrip("/").endswith("/submit")], path
        assert "submit application" not in html, path
    for route in _all_paths(stack.client.app):
        assert not route.rstrip("/").endswith("/submit"), route


def _all_paths(app: Any) -> list[str]:
    found: list[str] = []
    for route in app.routes:
        inner = getattr(route, "original_router", None)
        found.extend(_all_paths(inner) if inner is not None else [getattr(route, "path", "")])
    return found


def _unacknowledged(tmp_path: Path) -> tuple[Settings, TestClient]:
    settings = Settings(
        _env_file=None, data_dir=tmp_path / "fresh", features={"assisted_apply": True}
    )
    return settings, TestClient(create_app(UISettings(), app_settings=settings), base_url=BASE)


def test_unaccepted_notice_is_shown_and_can_be_accepted_in_the_ui(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC-006 AC-2 (FR-2): with no acknowledgement an apply page leads to the notice; a forged
    POST records nothing; a real one records it through the service the CLI uses."""
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    settings, client = _unacknowledged(tmp_path)
    calls = _spy(monkeypatch, "acknowledge_notice")

    sent = client.get("/apply/approvals", follow_redirects=False)
    assert sent.status_code == 303
    assert sent.headers["location"] == "/apply/notice"
    page = client.get("/apply/notice")
    assert page.status_code == 200
    assert "Responsible use of assisted apply" in page.text
    assert "You are responsible for what you submit" in page.text

    assert client.post("/apply/notice").status_code == 403
    assert calls == []
    assert service.notice_acknowledged(settings) is False

    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert token
    accepted = client.post(
        "/apply/notice", data={"csrf_token": token.group(1)}, follow_redirects=False
    )
    assert accepted.status_code == 303
    assert len(calls) == 1
    assert service.notice_acknowledged(settings) is True
    assert client.get("/apply/approvals").status_code == 200


def test_edit_field_uses_the_cli_service_and_voids_nothing_else(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC-006 AC-1 (FR-1): typing your own value in the UI is the CLI's `approve --edit`."""
    calls = _spy(monkeypatch, "revise_plan")
    response = stack.client.post(
        f"/apply/approvals/{APP_ID}/edit-field",
        data={"field_id": "first_name", "value": "Sam", "csrf_token": stack.token()},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert calls == [((APP_ID,), {"edits": {"first_name": "Sam"}})]
    field = next(f for f in stack.plan().fields if f.field_id == "first_name")
    assert field.value == "Sam"


def test_open_needs_an_approved_application_and_starts_one_session(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC-006 AC-3 (FR-4): "Open the form and fill it" runs the CLI's whole open session once,
    on a worker thread; before approval it is refused and nothing starts."""
    from odyssean.services import apply_fill

    sessions: list[tuple[str, bool]] = []
    done = threading.Event()

    def fake_session(_ctx: Any, application_id: str, *, fill: bool, on_opened: Any) -> Any:
        sessions.append((application_id, fill))
        on_opened(State.FILLED_AWAITING_USER, None)
        done.set()
        return service.OpenSessionReport(
            State.FILLED_AWAITING_USER, State.FILLED_AWAITING_USER.value, "next", None
        )

    monkeypatch.setattr(service, "run_open_session", fake_session)
    base = f"/apply/approvals/{APP_ID}"

    assert f'action="{base}/open"' not in stack.client.get(base).text
    early = stack.client.post(base + "/open", data={"csrf_token": stack.token()})
    assert early.status_code == 409
    assert stack.client.post(base + "/open").status_code == 403
    assert sessions == []

    stack.client.post(base + "/approve", data={"csrf_token": stack.token()})
    assert f'action="{base}/open"' in stack.client.get(base).text
    started = stack.client.post(
        base + "/open", data={"csrf_token": stack.token()}, follow_redirects=False
    )
    assert started.status_code == 303
    assert done.wait(5)
    assert sessions == [(APP_ID, True)]
    assert apply_fill.MAX_WAIT_SECONDS > 0


def _move_to(settings: Settings, target: State) -> None:
    engine = open_apply_store(settings)
    try:
        with engine.begin() as conn:
            conn.execute(
                update(applications)
                .where(applications.c.application_id == APP_ID)
                .values(state=target.value)
            )
    finally:
        engine.dispose()


def test_mark_submitted_and_outcome_use_the_cli_services(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC-006 AC-4 (FR-5): the user's word and the outcome are recorded by the same service
    functions as `apply mark-submitted` and `apply outcome`."""
    attest_calls = _spy(monkeypatch, "attest_submitted")
    outcome_calls = _spy(monkeypatch, "set_outcome")
    base = f"/apply/approvals/{APP_ID}"
    _move_to(stack.settings, State.SUBMIT_UNCONFIRMED)

    assert "I sent this application myself" in stack.client.get(base).text
    marked = stack.client.post(
        base + "/mark-submitted", data={"csrf_token": stack.token()}, follow_redirects=False
    )
    assert marked.status_code == 303
    assert attest_calls == [((APP_ID,), {})]
    assert stack.state() == State.USER_ATTESTED.value

    recorded = stack.client.post(
        base + "/outcome",
        data={"result": "interview", "csrf_token": stack.token()},
        follow_redirects=False,
    )
    assert recorded.status_code == 303
    assert outcome_calls == [((APP_ID, "interview"), {})]
    assert "recorded: interview" in stack.client.get(base).text


def test_plan_from_the_ui_reaches_plan_job_and_reports_a_job_it_cannot_plan(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC-006 AC-1 (FR-3): "Plan application" calls `plan_job`; a refusal is shown as a page."""
    seen: list[tuple[str, bool]] = []

    async def refuse(_ctx: Any, job_id: str, *, override_duplicate: bool = False) -> Any:
        seen.append((job_id, override_duplicate))
        raise service.ManualApplyError("not automatable; apply manually: https://example.org/j")

    monkeypatch.setattr(service, "plan_job", refuse)
    assert stack.client.post("/apply/plan", data={"job_id": "j-9"}).status_code == 403
    response = stack.client.post("/apply/plan", data={"job_id": "j-9", "csrf_token": stack.token()})
    assert seen == [("j-9", False)]
    assert response.status_code == 409
    assert "apply manually: https://example.org/j" in response.text


def test_unknown_application_is_404_and_feature_off_is_403(stack: Stack, tmp_path: Path) -> None:
    """FR-26: the UI honours the feature flag and the acknowledgement like the CLI."""
    assert stack.client.get("/apply/approvals/nope").status_code == 404
    off = Settings(_env_file=None, data_dir=tmp_path / "other")
    client = TestClient(create_app(UISettings(), app_settings=off), base_url=BASE)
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
