"""FR-20 (AC-20; A52): the approved set is hashed into the audit log; any later change re-asks."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine

from odyssean.apply.approval import (
    ApprovalError,
    ApprovalRequiredError,
    approve,
    edit_field,
    reject_field,
    verify_approval,
)
from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.models import ApplicationPlan, FieldPlan
from odyssean.apply.plan_store import load_plan, save_plan
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings
from odyssean.profile.models import CandidateProfile, Identity

NOW = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
APP = "app-1"


def _profile(name: str = "Alex Example") -> CandidateProfile:
    return CandidateProfile(
        profile_id="p1",
        parse_method="rules",
        source_file_hash="a" * 64,
        identity=Identity(name=name, email="alex@example.test"),
    )


def _plan() -> ApplicationPlan:
    ready = {"status": "ready", "origin": "profile"}
    return ApplicationPlan(
        application_id=APP,
        job_id="job-1",
        ats="greenhouse",
        apply_url="https://job-boards.greenhouse.io/acme/jobs/1",  # type: ignore[arg-type]
        fields=[
            FieldPlan(field_id="first_name", value="Alex", **ready),  # type: ignore[arg-type]
            FieldPlan(field_id="email", value="alex@example.test", **ready),  # type: ignore[arg-type]
            FieldPlan(field_id="notice", status="needs_user", origin="user_input", reason="blank"),
        ],
        state="awaiting_approval",
    )


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    return open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))


@pytest.fixture
def audit(engine: Engine) -> AuditLog:
    return AuditLog(engine, clock=lambda: NOW)


@pytest.fixture
def flow(engine: Engine, audit: AuditLog) -> HandWrittenFlow:
    handwritten = HandWrittenFlow(engine, audit, clock=lambda: NOW)
    handwritten.start(NewApplication(APP, "job-1", "Acme", "direct", "greenhouse"))
    handwritten.request_approval(APP)
    save_plan(engine, _plan(), at=NOW)
    return handwritten


def test_plan_round_trips_through_the_store(engine: Engine, flow: HandWrittenFlow) -> None:
    """A50 follow-up: the plan is persisted so approval and open can load it."""
    assert load_plan(engine, APP) == _plan()


def test_approval_writes_the_hash_to_the_audit_log(
    engine: Engine, audit: AuditLog, flow: HandWrittenFlow
) -> None:
    """AC-20: the approved-set hash is recorded in the audit log and on the application."""
    digest = approve(engine, audit, APP, _profile(), clock=lambda: NOW)
    assert flow.state_of(APP) is State.APPROVED
    records = [r for r in audit.records(APP) if r.event_type == "approval"]
    assert [r.payload["meta"]["approved_set_hash"] for r in records] == [digest]
    assert len(digest) == 64
    assert audit.verify().ok


def test_edit_after_approval_invalidates(
    engine: Engine, audit: AuditLog, flow: HandWrittenFlow
) -> None:
    """AC-20: editing a value after approval needs a fresh approval; the old one is void."""
    first = approve(engine, audit, APP, _profile(), clock=lambda: NOW)
    verify_approval(engine, audit, APP, _profile())  # still valid

    edit_field(engine, audit, APP, "first_name", "Alexandra", clock=lambda: NOW)

    assert flow.state_of(APP) is State.AWAITING_APPROVAL
    with pytest.raises(ApprovalRequiredError) as raised:
        verify_approval(engine, audit, APP, _profile())
    assert raised.value.exit_code == 3
    second = approve(engine, audit, APP, _profile(), clock=lambda: NOW)
    assert second != first
    plan = verify_approval(engine, audit, APP, _profile())
    assert next(f.value for f in plan.fields if f.field_id == "first_name") == "Alexandra"
    hashes = [
        r.payload["meta"]["approved_set_hash"]
        for r in audit.records(APP)
        if r.event_type == "approval"
    ]
    assert hashes == [first, second]


def test_profile_change_after_approval_forces_reapproval(
    engine: Engine, audit: AuditLog, flow: HandWrittenFlow
) -> None:
    """AC-20: a profile edit after approval voids it, even though no plan value changed."""
    approve(engine, audit, APP, _profile(), clock=lambda: NOW)
    with pytest.raises(ApprovalRequiredError):
        verify_approval(engine, audit, APP, _profile("Alex Changed"))
    assert flow.state_of(APP) is State.AWAITING_APPROVAL
    flags = [r for r in audit.records(APP) if r.event_type == "flag"]
    assert flags[-1].payload["meta"]["reason"] == "approval_invalidated"


def test_no_approval_means_refusal_with_exit_3(
    engine: Engine, audit: AuditLog, flow: HandWrittenFlow
) -> None:
    """FR-2: an application nobody approved cannot be opened."""
    with pytest.raises(ApprovalRequiredError) as raised:
        verify_approval(engine, audit, APP, _profile())
    assert raised.value.exit_code == 3


def test_reject_leaves_the_field_to_the_user(
    engine: Engine, audit: AuditLog, flow: HandWrittenFlow
) -> None:
    """FR-20: the user can reject a value; it is no longer ready and is never typed."""
    reject_field(engine, audit, APP, "email", clock=lambda: NOW)
    plan = load_plan(engine, APP)
    email = next(f for f in plan.fields if f.field_id == "email")
    assert (email.status, email.value) == ("needs_user", None)


def test_unknown_field_and_late_edits_are_refused(
    engine: Engine, audit: AuditLog, flow: HandWrittenFlow
) -> None:
    with pytest.raises(ApprovalError):
        edit_field(engine, audit, APP, "no_such_field", "x", clock=lambda: NOW)
    approve(engine, audit, APP, _profile(), clock=lambda: NOW)
    flow.open_browser(APP)
    with pytest.raises(ApprovalError):
        edit_field(engine, audit, APP, "first_name", "Late", clock=lambda: NOW)
    assert flow.state_of(APP) is State.OPENING


def test_approve_requires_a_stored_plan(engine: Engine, audit: AuditLog) -> None:
    HandWrittenFlow(engine, audit, clock=lambda: NOW).start(
        NewApplication("app-2", "job-2", "Acme", "direct", "greenhouse")
    )
    with pytest.raises(ApprovalError):
        approve(engine, audit, "app-2", _profile(), clock=lambda: NOW)
