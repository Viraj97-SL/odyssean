"""Apply state machine (FR-25): a transition table and persisted state.

States follow SPEC-003 section 8.1. `blocked_captcha` is resumable by the user; `submit_unconfirmed`
waits for a user attestation or later evidence. Terminal states have no outgoing edge. Every
change goes through `StateMachine.transition`, which checks the table, updates the stored state
only if it still holds the expected value, and writes an `application_events` row.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import Engine, insert, select, update

from atalanta.apply.store.tables import application_events, applications
from atalanta.apply.telemetry import log_transition


class State(StrEnum):
    PLANNED = "planned"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    OPENING = "opening"
    FILLING = "filling"
    FILLED_AWAITING_USER = "filled_awaiting_user"
    BLOCKED_CAPTCHA = "blocked_captcha"
    SUBMIT_UNCONFIRMED = "submit_unconfirmed"
    CONFIRMED = "confirmed"
    USER_ATTESTED = "user_attested"
    ABANDONED = "abandoned"
    FAILED = "failed"
    UNSUPPORTED_FORM = "unsupported_form"
    JOB_CLOSED = "job_closed"


S = State
TERMINAL_STATES: Final = frozenset(
    {S.CONFIRMED, S.USER_ATTESTED, S.ABANDONED, S.FAILED, S.UNSUPPORTED_FORM, S.JOB_CLOSED}
)
RESUMABLE_STATES: Final = frozenset({S.BLOCKED_CAPTCHA})
_STOPS: Final = frozenset({S.UNSUPPORTED_FORM, S.JOB_CLOSED, S.FAILED, S.ABANDONED})

TRANSITIONS: Final[Mapping[State, frozenset[State]]] = {
    S.PLANNED: frozenset({S.AWAITING_APPROVAL, S.ABANDONED, S.FAILED}),
    S.AWAITING_APPROVAL: frozenset({S.APPROVED, S.PLANNED, S.ABANDONED}),
    # A later edit of a value or the profile invalidates approval (FR-20).
    S.APPROVED: frozenset({S.OPENING, S.AWAITING_APPROVAL, S.ABANDONED}),
    S.OPENING: frozenset({S.FILLING, S.BLOCKED_CAPTCHA, S.FILLED_AWAITING_USER}) | _STOPS,
    # A browser crash mid-fill goes straight to filled_awaiting_user (reopen, never re-fill).
    S.FILLING: frozenset({S.FILLED_AWAITING_USER, S.BLOCKED_CAPTCHA}) | _STOPS,
    S.FILLED_AWAITING_USER: frozenset({S.CONFIRMED, S.SUBMIT_UNCONFIRMED, S.BLOCKED_CAPTCHA})
    | _STOPS,
    S.BLOCKED_CAPTCHA: frozenset({S.FILLING, S.FILLED_AWAITING_USER, S.FAILED, S.ABANDONED}),
    S.SUBMIT_UNCONFIRMED: frozenset({S.USER_ATTESTED, S.CONFIRMED, S.ABANDONED}),
    **{terminal: frozenset[State]() for terminal in TERMINAL_STATES},
}


class IllegalTransitionError(RuntimeError):
    """The requested change is not in the table, or the stored state moved underneath us."""


def is_legal(source: State, target: State) -> bool:
    return target in TRANSITIONS[source]


class StateMachine:
    def __init__(
        self, engine: Engine, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._engine = engine
        self._clock = clock

    def state_of(self, application_id: str) -> State:
        with self._engine.connect() as conn:
            raw = conn.execute(
                select(applications.c.state).where(applications.c.application_id == application_id)
            ).scalar_one_or_none()
        if raw is None:
            raise KeyError(application_id)
        return State(raw)

    def transition(
        self,
        application_id: str,
        target: State,
        *,
        expected: State | None = None,
        detail: Mapping[str, Any] | None = None,
    ) -> State:
        """Move to `target`. `expected` guards against another process changing the state."""
        now = self._clock()
        with self._engine.begin() as conn:
            raw = conn.execute(
                select(applications.c.state).where(applications.c.application_id == application_id)
            ).scalar_one_or_none()
            if raw is None:
                raise KeyError(application_id)
            source = State(raw)
            if expected is not None and source is not expected:
                raise IllegalTransitionError(f"state is {source.value}, expected {expected.value}")
            if not is_legal(source, target):
                raise IllegalTransitionError(f"{source.value} -> {target.value} is not allowed")
            changed = conn.execute(
                update(applications)
                .where(
                    applications.c.application_id == application_id,
                    applications.c.state == source.value,
                )
                .values(state=target.value, updated_at=now)
            ).rowcount
            if changed != 1:
                raise IllegalTransitionError("state changed concurrently")
            conn.execute(
                insert(application_events).values(
                    application_id=application_id,
                    event_type="transition",
                    from_state=source.value,
                    to_state=target.value,
                    at=now,
                    detail=dict(detail) if detail else None,
                )
            )
        log_transition(application_id, source.value, target.value)
        return target
