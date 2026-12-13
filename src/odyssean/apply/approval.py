"""Approval of a plan (A52; FR-20; AC-20): the approved set is hashed, and any change voids it.

`approve` hashes what would be typed (every field's id, status and value, the apply URL) together
with a fingerprint of the profile, stores the hash on the application and writes it to the audit
log through `ApplyFlow.approve`. `verify_approval` recomputes the hash from the stored plan and
the current profile: if either changed, approval is withdrawn (`approved -> awaiting approval`)
and `ApprovalRequiredError` (exit code 3) is raised. Edits and rejections are allowed only before
the browser opens; one made after approval withdraws it at once.

The service functions take the engine and audit log so the CLI (A55) and the UI (A56) share them.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Engine, select

from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import IllegalTransitionError, State
from odyssean.apply.models import ApplicationPlan, FieldPlan
from odyssean.apply.plan_store import PlanNotFoundError, load_plan, save_plan
from odyssean.apply.store.tables import applications
from odyssean.profile.models import CandidateProfile

EXIT_POLICY_REFUSAL: Final = 3
_EDITABLE: Final = frozenset({State.AWAITING_APPROVAL, State.APPROVED})
# States in which a standing approval is what authorises the work being done.
_APPROVED_STATES: Final = frozenset(
    {
        State.APPROVED,
        State.OPENING,
        State.FILLING,
        State.FILLED_AWAITING_USER,
        State.BLOCKED_CAPTCHA,
    }
)
_Clock = Callable[[], datetime]


class ApprovalError(RuntimeError):
    """The requested approval step is not possible (unknown field, wrong state, no plan)."""


class ApprovalRequiredError(RuntimeError):
    """Opening was refused because there is no valid approval (FR-2, FR-20); maps to exit 3."""

    exit_code = EXIT_POLICY_REFUSAL


def profile_fingerprint(profile: CandidateProfile) -> str:
    return hashlib.sha256(profile.model_dump_json().encode("utf-8")).hexdigest()


def approved_set_hash(plan: ApplicationPlan, profile: CandidateProfile) -> str:
    """SHA-256 over the plan's typed content and the profile fingerprint, in a fixed order."""
    rows = sorted([f.field_id, f.status, f.value] for f in plan.fields)
    canonical = json.dumps(
        {
            "apply_url": str(plan.apply_url),
            "fields": rows,
            "job_id": plan.job_id,
            "profile": profile_fingerprint(profile),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _flow(engine: Engine, audit: AuditLog, clock: _Clock) -> HandWrittenFlow:
    return HandWrittenFlow(engine, audit, clock=clock)


def _stored_hash(engine: Engine, application_id: str) -> str | None:
    with engine.connect() as conn:
        return conn.execute(
            select(applications.c.approved_set_hash).where(
                applications.c.application_id == application_id
            )
        ).scalar_one_or_none()


def _load(engine: Engine, application_id: str) -> ApplicationPlan:
    try:
        return load_plan(engine, application_id)
    except PlanNotFoundError as error:
        raise ApprovalError("no plan is stored for this application; run apply plan") from error


def approve(
    engine: Engine,
    audit: AuditLog,
    application_id: str,
    profile: CandidateProfile,
    *,
    clock: _Clock = lambda: datetime.now(UTC),
) -> str:
    """Approve the stored plan as it stands; returns the approved-set hash."""
    plan = _load(engine, application_id)
    digest = approved_set_hash(plan, profile)
    try:
        _flow(engine, audit, clock).approve(application_id, digest)
    except IllegalTransitionError as error:
        raise ApprovalError(f"cannot approve: {error}") from error
    return digest


def _replace(plan: ApplicationPlan, new: FieldPlan) -> ApplicationPlan:
    if all(f.field_id != new.field_id for f in plan.fields):
        raise ApprovalError(f"the plan has no field {new.field_id!r}")
    fields = [new if f.field_id == new.field_id else f for f in plan.fields]
    return plan.model_copy(update={"fields": fields})


def _change(
    engine: Engine,
    audit: AuditLog,
    application_id: str,
    new: FieldPlan,
    clock: _Clock,
) -> ApplicationPlan:
    flow = _flow(engine, audit, clock)
    state = flow.state_of(application_id)
    if state not in _EDITABLE:
        raise ApprovalError(f"the plan can no longer be edited in state {state.value}")
    plan = _replace(_load(engine, application_id), new)
    save_plan(engine, plan, at=clock())
    audit.append(application_id, "flag", meta={"reason": "plan_edited", "field_id": new.field_id})
    if state is State.APPROVED:
        flow.invalidate_approval(application_id)
    return plan


def edit_field(
    engine: Engine,
    audit: AuditLog,
    application_id: str,
    field_id: str,
    value: str,
    *,
    clock: _Clock = lambda: datetime.now(UTC),
) -> ApplicationPlan:
    """Set the user's own value for a field (origin `user_input`); voids a standing approval."""
    if not value.strip():
        raise ApprovalError("an edited value cannot be empty; reject the field instead")
    new = FieldPlan(field_id=field_id, status="ready", value=value, origin="user_input")
    return _change(engine, audit, application_id, new, clock)


def reject_field(
    engine: Engine,
    audit: AuditLog,
    application_id: str,
    field_id: str,
    *,
    clock: _Clock = lambda: datetime.now(UTC),
) -> ApplicationPlan:
    """Take a value out of the approved set; the field is left for the user to fill by hand."""
    new = FieldPlan(
        field_id=field_id,
        status="needs_user",
        origin="user_input",
        reason="rejected by the user",
    )
    return _change(engine, audit, application_id, new, clock)


def verify_approval(
    engine: Engine,
    audit: AuditLog,
    application_id: str,
    profile: CandidateProfile,
    *,
    clock: _Clock = lambda: datetime.now(UTC),
) -> ApplicationPlan:
    """The approved plan, or `ApprovalRequiredError` (and approval withdrawn if it went stale)."""
    flow = _flow(engine, audit, clock)
    state = flow.state_of(application_id)
    if state not in _APPROVED_STATES:
        raise ApprovalRequiredError("the plan has not been approved; run apply approve first")
    plan = _load(engine, application_id)
    if _stored_hash(engine, application_id) != approved_set_hash(plan, profile):
        if state is State.APPROVED:
            flow.invalidate_approval(application_id)
        raise ApprovalRequiredError("the plan or the profile changed after approval; approve again")
    return plan
