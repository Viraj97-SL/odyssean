"""FR-2, FR-20, FR-25 (AC-2, AC-20, AC-25; A53): `open --fill` fills approved values and stops.

Headless Chromium against the localhost mock ATS only. The tool must never submit: the server
records every POST, and the only POST in this file is the one the test harness (the "human")
makes with `human_click_submit` after the orchestration has finished.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from apply_harness import ats_page, ats_server, human_click_submit  # noqa: F401

from mock_ats import MockAtsServer
from odyssean.apply.adapters.greenhouse import GreenhouseAdapter
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.approval import (
    ApprovalRequiredError,
    approve,
    edit_field,
    reject_field,
)
from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.launch import LaunchSpec
from odyssean.apply.mapping.rules import FILE_CV
from odyssean.apply.models import ApplicationPlan, FieldPlan
from odyssean.apply.open import BrowserSession, CvFile, OpenRequest, open_and_fill
from odyssean.apply.plan_store import save_plan
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings
from odyssean.profile.models import CandidateProfile, Identity

pytestmark = [pytest.mark.browser, pytest.mark.enable_socket]

NOW = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
FIRST = "job_application[first_name]"
LAST = "job_application[last_name]"
EMAIL = "job_application[email]"
PHONE = "job_application[phone]"
RESUME = "job_application[resume]"
ALLOW = Allowlist([], localhost_harness=True)


class Opener:
    """Hands out the shared headless page and remembers every launch it was asked for."""

    def __init__(self, page: Any) -> None:
        self.page = page
        self.specs: list[LaunchSpec] = []

    def __call__(self, spec: LaunchSpec) -> BrowserSession:
        self.specs.append(spec)
        return BrowserSession(self.page, lambda: None)


class Rig:
    def __init__(self, tmp_path: Path, server: MockAtsServer, page: Any) -> None:
        self.server = server
        self.engine = open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))
        self.audit = AuditLog(self.engine, clock=lambda: NOW)
        self.flow = HandWrittenFlow(self.engine, self.audit, clock=lambda: NOW)
        self.opener = Opener(page)
        self.page = page
        self.tmp = tmp_path
        self.cv = tmp_path / "cv-store" / "abc.pdf"
        self.cv.parent.mkdir()
        self.cv.write_bytes(b"%PDF-1.4 synthetic cv")
        self.profile = CandidateProfile(
            profile_id="p1",
            parse_method="rules",
            source_file_hash="a" * 64,
            identity=Identity(name="Ada Example", email="ada@example.test"),
        )

    def plan(self, app: str) -> None:
        ready = {"status": "ready", "origin": "profile"}
        fields = [
            FieldPlan(field_id=FIRST, value="Ada", **ready),  # type: ignore[arg-type]
            FieldPlan(field_id=LAST, value="Example", **ready),  # type: ignore[arg-type]
            FieldPlan(field_id=EMAIL, value="ada@example.test", **ready),  # type: ignore[arg-type]
            FieldPlan(
                field_id=RESUME,
                value="CV.pdf",
                rule_id=FILE_CV,
                **ready,  # type: ignore[arg-type]
            ),
            FieldPlan(field_id=PHONE, status="needs_user", origin="user_input", reason="blank"),
        ]
        self.flow.start(NewApplication(app, "job-1", "Northwind", "direct", "greenhouse"))
        self.flow.request_approval(app)
        save_plan(
            self.engine,
            ApplicationPlan(
                application_id=app,
                job_id="job-1",
                ats="greenhouse",
                apply_url=self.server.url_for("greenhouse", "gh01"),  # type: ignore[arg-type]
                fields=fields,
                state="awaiting_approval",
            ),
            at=NOW,
        )

    def approve(self, app: str) -> None:
        approve(self.engine, self.audit, app, self.profile, clock=lambda: NOW)

    def request(self, app: str, *, headless: bool = True) -> OpenRequest:
        return OpenRequest(
            application_id=app,
            engine=self.engine,
            audit=self.audit,
            profile=self.profile,
            adapter=GreenhouseAdapter(),
            allowlist=ALLOW,
            opener=self.opener,
            staging_dir=self.tmp / "staging",
            cv=CvFile(self.cv, _sha(self.cv)),
            harness_headless=headless,
            clock=lambda: NOW,
        )

    def value(self, name: str) -> str:
        return str(self.page.input_value(f'[name="{name}"]'))


def _sha(path: Path) -> str:
    from odyssean.apply.fill.upload import sha256_of

    return sha256_of(path)


@pytest.fixture
def rig(tmp_path: Path, server: MockAtsServer, page: Any) -> Iterator[Rig]:
    server.clear()
    yield Rig(tmp_path, server, page)
    server.clear()


def test_full_flow_zero_posts_before_harness_click(rig: Rig) -> None:
    """AC-2, AC-20: approved values are typed, the flow ends awaiting the user, nothing posts."""
    rig.plan("app-1")
    rig.approve("app-1")

    result = open_and_fill(rig.request("app-1"))

    assert result.state is State.FILLED_AWAITING_USER
    assert rig.flow.state_of("app-1") is State.FILLED_AWAITING_USER
    assert [rig.value(n) for n in (FIRST, LAST, EMAIL)] == ["Ada", "Example", "ada@example.test"]
    assert rig.page.eval_on_selector(f'[name="{RESUME}"]', "e => e.files[0].name") == "CV.pdf"
    assert rig.server.posts() == []  # the tool itself never submitted

    human_click_submit(rig.page, validate=False)  # the harness plays the human
    assert len(rig.server.posts()) == 1
    audit_types = [r.event_type for r in rig.audit.records("app-1")]
    assert audit_types.count("browser_opened") == 1
    assert audit_types.count("approval") == 1
    assert rig.audit.verify().ok


def test_only_approved_values_are_typed(rig: Rig) -> None:
    """AC-20: a `needs_user` field stays empty, and a rejected one is not typed either."""
    rig.plan("app-1")
    reject_field(rig.engine, rig.audit, "app-1", LAST, clock=lambda: NOW)
    edit_field(rig.engine, rig.audit, "app-1", FIRST, "Augusta", clock=lambda: NOW)
    rig.approve("app-1")

    open_and_fill(rig.request("app-1"))

    assert rig.value(FIRST) == "Augusta"  # the edited value
    assert rig.value(LAST) == ""  # rejected
    assert rig.value(PHONE) == ""  # needs_user
    assert rig.server.posts() == []


def test_refuses_without_approval_with_exit_3(rig: Rig) -> None:
    """AC-2: no approval means no browser and exit code 3."""
    rig.plan("app-1")
    with pytest.raises(ApprovalRequiredError) as raised:
        open_and_fill(rig.request("app-1"))
    assert raised.value.exit_code == 3
    assert rig.opener.specs == []
    assert rig.flow.state_of("app-1") is State.AWAITING_APPROVAL


def test_changed_profile_after_approval_refuses_to_open(rig: Rig) -> None:
    """AC-20: approval is bound to the profile; a changed profile sends the user back to approve."""
    rig.plan("app-1")
    rig.approve("app-1")
    request = rig.request("app-1")
    changed = request.profile.model_copy(update={"summary": "A different summary."})
    with pytest.raises(ApprovalRequiredError):
        open_and_fill(OpenRequest(**{**request.__dict__, "profile": changed}))
    assert rig.opener.specs == []
    assert rig.flow.state_of("app-1") is State.AWAITING_APPROVAL


def test_launch_is_headed_unless_the_localhost_harness_asks(rig: Rig) -> None:
    """FR-3: a visible browser by default; a failed launch ends the application as failed."""
    rig.plan("app-1")
    rig.approve("app-1")

    def broken(spec: LaunchSpec) -> BrowserSession:
        rig.opener.specs.append(spec)
        raise OSError("no display")

    request = rig.request("app-1", headless=False)
    with pytest.raises(OSError, match="no display"):
        open_and_fill(OpenRequest(**{**request.__dict__, "opener": broken}))
    assert [s.headless for s in rig.opener.specs] == [False]
    assert rig.flow.state_of("app-1") is State.FAILED


def test_crash_reopens_at_awaiting_user_without_refilling(rig: Rig) -> None:
    """AC-25: after a crash mid-fill the page reopens, nothing is typed again, state is awaiting."""
    rig.plan("app-1")
    rig.approve("app-1")
    rig.flow.open_browser("app-1")
    rig.flow.begin_fill("app-1")
    rig.flow.record_filled("app-1", [FIRST])  # ... and then the process died

    result = open_and_fill(rig.request("app-1"))

    assert result.resumed is True
    assert result.already_filled == frozenset({FIRST})
    assert result.state is State.FILLED_AWAITING_USER
    assert rig.page.url.startswith(rig.server.base_url)
    assert [rig.value(n) for n in (FIRST, LAST, EMAIL)] == ["", "", ""]
    assert rig.server.posts() == []
    flags = [r for r in rig.audit.records("app-1") if r.event_type == "field_filled"]
    assert len(flags) == 1  # only the one recorded before the crash
