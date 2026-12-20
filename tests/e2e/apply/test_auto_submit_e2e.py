"""SPEC-006 section 3.1 (FR-15, FR-19; AC-12, AC-16): `submit_mode = "auto"` end to end.

Headless Chromium against the localhost mock ATS only. With the default settings the tool still
never submits (the server records no POST). With `submit_mode = "auto"` the approved, filled form
is submitted by one click and the existing confirmation watcher reaches `confirmed`. A CAPTCHA
on the page means no click at all: the application goes to `blocked_captcha` for the user.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from apply_harness import ats_page, ats_server  # noqa: F401 - fixtures `page` and `server`
from test_never_submits import ALLOW, NOW, Rig

from mock_ats import MockAtsServer
from odyssean.apply.ack import NOTICE_VERSION, AckStore
from odyssean.apply.adapters.greenhouse import GreenhouseAdapter
from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.flow.auto_submit import AutoSubmitRequest, auto_submit
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.models import ApplicationPlan, FieldPlan
from odyssean.apply.open import OpenResult, open_and_fill
from odyssean.apply.plan_store import save_plan
from odyssean.apply.settings import ApplySettings
from odyssean.config.settings import Settings
from odyssean.services import apply as service
from odyssean.services.apply_env import ApplyEnvironment

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

APP = "app-1"
AUTO = ApplySettings.model_validate({"submit_mode": "auto"})
# What a site would add to its own page; the harness plays the site here, never the tool.
ADD_CAPTCHA_WIDGET = (
    "() => { const d = document.createElement('div'); d.className = 'g-recaptcha';"
    " document.querySelector('form').appendChild(d); }"
)


@pytest.fixture
def rig(tmp_path: Path, server: MockAtsServer, page: Any) -> Iterator[Rig]:
    server.clear()
    made = Rig(tmp_path, server, page)
    AckStore(made.engine).acknowledge(NOTICE_VERSION)
    yield made
    server.clear()


def _filled(rig: Rig) -> OpenResult:
    rig.plan(APP)
    rig.approve(APP)
    result = open_and_fill(rig.request(APP))
    assert result.state is State.FILLED_AWAITING_USER
    assert rig.server.posts() == []
    return result


def _request(rig: Rig, result: OpenResult, settings: ApplySettings) -> AutoSubmitRequest:
    return AutoSubmitRequest(
        application_id=APP,
        engine=rig.engine,
        audit=rig.audit,
        settings=settings,
        profile=rig.profile,
        adapter=GreenhouseAdapter(),
        allowlist=ALLOW,
        page=rig.page,
        outcomes=result.outcomes,
        clock=lambda: NOW,
    )


def test_default_mode_leaves_the_filled_form_unsubmitted(rig: Rig) -> None:
    """AC-16: with `submit_mode` unset the step does nothing; the server sees no POST."""
    result = _filled(rig)
    before = [r.event_type for r in rig.audit.records()]

    outcome = auto_submit(_request(rig, result, ApplySettings()))

    assert (outcome.submitted, outcome.reason) == (False, "manual_mode")
    assert rig.server.posts() == []
    assert rig.flow.state_of(APP) is State.FILLED_AWAITING_USER
    assert [r.event_type for r in rig.audit.records()] == before


def test_auto_submit_reaches_confirmed_on_the_mock_form(rig: Rig) -> None:
    """Section 3.1, FR-19: one POST, `confirmed` from page evidence, a full audit trail."""
    result = _filled(rig)

    outcome = auto_submit(_request(rig, result, AUTO))

    assert outcome.submitted is True
    assert outcome.state is State.CONFIRMED
    assert rig.flow.state_of(APP) is State.CONFIRMED
    assert len(rig.server.posts()) == 1
    assert rig.page.url.split("?")[0].endswith("/greenhouse/gh01/confirmation")
    records = rig.audit.records(APP)
    types = [r.event_type for r in records]
    assert types.count("orchestrator_decision") == 1
    assert types.count("confirmation_evidence") == 1
    flags = [r.payload["meta"].get("flag") for r in records if r.event_type == "flag"]
    assert flags.count("auto_submit_click") == 1
    assert rig.audit.verify().ok

    again = auto_submit(_request(rig, result, AUTO))  # nothing is ever submitted twice
    assert again.submitted is False
    assert len(rig.server.posts()) == 1


def test_captcha_on_the_filled_page_is_never_submitted(rig: Rig) -> None:
    """FR-15, AC-12: a CAPTCHA widget stops the step: `blocked_captcha`, no POST, no retry."""
    result = _filled(rig)
    rig.page.evaluate(ADD_CAPTCHA_WIDGET)

    outcome = auto_submit(_request(rig, result, AUTO))

    assert (outcome.submitted, outcome.reason) == (False, "challenge")
    assert outcome.state is State.BLOCKED_CAPTCHA
    assert rig.server.posts() == []
    assert not rig.page.is_closed()
    types = [r.event_type for r in rig.audit.records(APP)]
    assert types.count("captcha_stop") == 1
    assert "orchestrator_decision" not in types

    again = auto_submit(_request(rig, result, AUTO))  # still blocked: the user must act
    assert (again.submitted, again.reason) == (False, "not_filled")
    assert rig.server.posts() == []


def test_mock_captcha_form_stops_before_filling_and_is_never_submitted(rig: Rig) -> None:
    """FR-15: the mock CAPTCHA form (hostile h01) never gets as far as the submit step."""
    ready = {"status": "ready", "origin": "profile"}
    rig.flow.start(NewApplication(APP, "job-1", "Northwind", "direct", "greenhouse"))
    rig.flow.request_approval(APP)
    plan = ApplicationPlan(
        application_id=APP,
        job_id="job-1",
        ats="greenhouse",
        apply_url=rig.server.url_for("hostile", "h01"),
        fields=[
            FieldPlan(field_id="name", value="Ada Example", **ready),
            FieldPlan(field_id="email", value="ada@example.test", **ready),
        ],
        state="awaiting_approval",
    )
    save_plan(rig.engine, plan, at=NOW)
    rig.approve(APP)

    result = open_and_fill(rig.request(APP))
    outcome = auto_submit(_request(rig, result, AUTO))

    assert result.state is State.BLOCKED_CAPTCHA
    assert (outcome.submitted, outcome.reason) == (False, "not_filled")
    assert rig.flow.state_of(APP) is State.BLOCKED_CAPTCHA
    assert rig.server.posts() == []


# ---- through the service: what the CLI and the UI call ----------------------------------------


class _Waits:
    def __init__(self, server: MockAtsServer) -> None:
        self._server = server
        self.posts_seen: list[int] = []

    def __call__(self, session: Any, tick: Any) -> None:
        self.posts_seen.append(len(self._server.posts()))


def _context(
    rig: Rig, settings: ApplySettings, waits: _Waits, monkeypatch: pytest.MonkeyPatch
) -> service.ApplyContext:
    def factory(_settings: Settings, _apply: ApplySettings) -> ApplyEnvironment:
        async def unused(url: str) -> Any:
            raise AssertionError("opening never fetches the posting")

        return ApplyEnvironment(
            registry=default_registry(),
            allowlist=ALLOW,
            opener=rig.opener,
            schema_loader=lambda adapter, url: None,
            fetch_posting=unused,
            wait_for_user=waits,
            harness_headless=True,
        )

    stored = service.StoredCv(rig.profile, rig.request(APP).cv)
    monkeypatch.setattr(service, "load_stored_cv", lambda ctx: stored)
    return service.ApplyContext(
        Settings(_env_file=None, data_dir=rig.tmp / "data"), settings, rig.engine, factory
    )


def test_open_session_in_auto_mode_submits_and_confirms(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Section 3.1: `run_open_session` fills, submits once and reports `confirmed`."""
    rig.plan(APP)
    rig.approve(APP)
    waits = _Waits(rig.server)

    report = service.run_open_session(_context(rig, AUTO, waits, monkeypatch), APP, fill=True)

    assert report.opened_state is State.FILLED_AWAITING_USER
    assert report.final_state == State.CONFIRMED.value
    assert report.auto_submit is not None
    assert report.auto_submit.submitted is True
    assert len(rig.server.posts()) == 1
    assert waits.posts_seen == []  # confirmed: nothing was left for the user
    assert rig.audit.verify().ok


def test_open_session_in_default_mode_waits_for_the_user_and_never_submits(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-16: default settings keep SPEC-003: filled, handed to the user, zero POSTs."""
    rig.plan(APP)
    rig.approve(APP)
    waits = _Waits(rig.server)
    ctx = _context(rig, ApplySettings(), waits, monkeypatch)

    report = service.run_open_session(ctx, APP, fill=True)

    assert report.final_state == State.FILLED_AWAITING_USER.value
    assert report.auto_submit is None
    assert waits.posts_seen == [0]
    assert rig.server.posts() == []
    assert "orchestrator_decision" not in [r.event_type for r in rig.audit.records()]
