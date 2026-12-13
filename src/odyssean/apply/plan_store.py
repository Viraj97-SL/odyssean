"""Persisted application plans (A52; FR-20).

A plan is stored as a `plan_saved` row in `application_events`; the newest row is the current
plan, so an edit appends a new version and the earlier ones stay as history. The plan carries the
values that will be typed, so it lives only in the owner-only apply store, never in the audit log
(which keeps hashes).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Engine, insert, select

from odyssean.apply.models import ApplicationPlan
from odyssean.apply.store.tables import application_events

PLAN_EVENT: Final = "plan_saved"


class PlanNotFoundError(LookupError):
    """No plan was stored for this application."""


def save_plan(engine: Engine, plan: ApplicationPlan, *, at: datetime | None = None) -> None:
    """Append `plan` as the current version for its application."""
    with engine.begin() as conn:
        conn.execute(
            insert(application_events).values(
                application_id=plan.application_id,
                event_type=PLAN_EVENT,
                at=at or datetime.now(UTC),
                detail=plan.model_dump(mode="json"),
            )
        )


def load_plan(engine: Engine, application_id: str) -> ApplicationPlan:
    """The current plan, or `PlanNotFoundError`."""
    with engine.connect() as conn:
        detail = conn.execute(
            select(application_events.c.detail)
            .where(
                application_events.c.application_id == application_id,
                application_events.c.event_type == PLAN_EVENT,
            )
            .order_by(application_events.c.id.desc())
            .limit(1)
        ).scalar_one_or_none()
    if detail is None:
        raise PlanNotFoundError(application_id)
    return ApplicationPlan.model_validate(detail)
