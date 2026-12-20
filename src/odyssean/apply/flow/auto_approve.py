"""Automatic approval (SPEC-006 section 3.1, FR-9; AC-13): off unless `approval_mode = "auto"`.

A plan is approved without the user only when nothing in it needs the user: every field is
`ready`, none is `needs_user`, `unmapped` or `refused`, and every value came from the profile, a
fact the user recorded, or the user's own edit. A model-written answer is never approved unseen,
nor is a field placed by a weak label match or by the tier-2 mapper (its confidence is at or
below the weak-match score), and an unanswered sensitive question is a `needs_user` field, so it
always stops here (FR-17).
The approval is the ordinary one (same hash, same state change), recorded with `who: "auto"`.
A plan that does not qualify stays `awaiting_approval`, with the reason codes in the audit log.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Engine

from odyssean.apply.approval import approved_set_hash
from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.modes import AUTO, AUTO_ACTOR, require_auto_allowed
from odyssean.apply.mapping.rules import WEAK_SCORE
from odyssean.apply.models import ApplicationPlan, FieldPlan
from odyssean.apply.plan_store import load_plan
from odyssean.apply.settings import ApplySettings
from odyssean.profile.models import CandidateProfile

DECISION_EVENT: Final = "orchestrator_decision"
ACTION: Final = "auto_approve"
# Origins a value may have to be approved unseen: never `llm_answer`.
_UNSEEN_OK_ORIGINS: Final = frozenset({"profile", "user_fact", "user_input"})


@dataclass(frozen=True)
class AutoApproval:
    approved: bool
    reasons: tuple[str, ...] = ()  # codes only: why the plan was left for the user
    approved_set_hash: str | None = None


def approval_obstacles(plan: ApplicationPlan) -> tuple[str, ...]:
    """Reason codes that keep a plan in front of the user; empty when it may be approved."""
    if not plan.fields:
        return ("empty_plan",)
    codes = [f"field_{f.status}" for f in plan.fields if f.status != "ready"]
    ready = [f for f in plan.fields if f.status == "ready"]
    if any(f.origin not in _UNSEEN_OK_ORIGINS for f in ready):
        codes.append("model_written_answer")
    if any(_weakly_mapped(f) for f in ready):
        codes.append("unverified_mapping")
    return tuple(dict.fromkeys(codes))


def _weakly_mapped(field: FieldPlan) -> bool:
    """A mapping no stronger than a weak label match, or one a model placed (FR-9: unverified)."""
    return field.confidence is not None and field.confidence <= WEAK_SCORE


def auto_approve(
    engine: Engine,
    audit: AuditLog,
    settings: ApplySettings,
    application_id: str,
    profile: CandidateProfile,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> AutoApproval:
    """Approve the stored plan if `approval_mode` is auto and nothing in it needs the user."""
    if settings.approval_mode != AUTO:
        return AutoApproval(False, ("manual_mode",))
    require_auto_allowed(engine, audit, settings)
    flow = HandWrittenFlow(engine, audit, clock=clock)
    if flow.state_of(application_id) is not State.AWAITING_APPROVAL:
        return AutoApproval(False, ("not_awaiting_approval",))
    plan = load_plan(engine, application_id)
    obstacles = approval_obstacles(plan)
    if obstacles:
        meta = {"action": ACTION, "decision": "needs_user", "reasons": list(obstacles)}
        audit.append(application_id, DECISION_EVENT, meta=meta)
        return AutoApproval(False, obstacles)
    digest = approved_set_hash(plan, profile)
    flow.approve(application_id, digest, who=AUTO_ACTOR)
    return AutoApproval(True, (), digest)
