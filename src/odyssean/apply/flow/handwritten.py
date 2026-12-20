"""Hand-written `ApplyFlow` (FR-25, NFR-3): the default implementation over the apply store.

State lives in the store, so a new instance (a restarted process) continues where the last one
stopped. Filled fields are persisted as events, which is what stops a recovery from re-filling.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import Engine, insert, select, update

from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.machine import State, StateMachine
from odyssean.apply.flow.protocol import USER_ACTOR, NewApplication, ResumeInfo, approval_meta
from odyssean.apply.store.tables import application_events, applications

_FINAL_EVENT: Final = {
    State.BLOCKED_CAPTCHA: "captcha_stop",
    State.CONFIRMED: "confirmation_evidence",
    State.SUBMIT_UNCONFIRMED: "confirmation_evidence",
    State.USER_ATTESTED: "user_event",
}
# A crash in these states reopens at awaiting user: whatever was filled stays filled.
_CRASH_STATES: Final = frozenset({State.OPENING, State.FILLING})


class HandWrittenFlow:
    def __init__(
        self,
        engine: Engine,
        audit: AuditLog,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._audit = audit
        self._clock = clock
        self._machine = StateMachine(engine, clock=clock)

    def start(self, application: NewApplication) -> State:
        now = self._clock()
        with self._engine.begin() as conn:
            conn.execute(
                insert(applications).values(
                    application_id=application.application_id,
                    job_id=application.job_id,
                    employer=application.employer,
                    source_channel=application.source_channel,
                    ats=application.ats,
                    state=State.PLANNED.value,
                    created_at=now,
                    updated_at=now,
                )
            )
        self._audit.append(application.application_id, "plan_created")
        return State.PLANNED

    def state_of(self, application_id: str) -> State:
        return self._machine.state_of(application_id)

    def request_approval(self, application_id: str) -> State:
        return self._machine.transition(application_id, State.AWAITING_APPROVAL)

    def approve(
        self, application_id: str, approved_set_hash: str, *, who: str = USER_ACTOR
    ) -> State:
        state = self._machine.transition(
            application_id, State.APPROVED, expected=State.AWAITING_APPROVAL
        )
        self._set_hash(application_id, approved_set_hash)
        self._audit.append(application_id, "approval", meta=approval_meta(approved_set_hash, who))
        return state

    def invalidate_approval(self, application_id: str) -> State:
        state = self._machine.transition(application_id, State.AWAITING_APPROVAL)
        self._set_hash(application_id, None)
        self._audit.append(application_id, "flag", meta={"reason": "approval_invalidated"})
        return state

    def open_browser(self, application_id: str) -> State:
        state = self._machine.transition(application_id, State.OPENING)
        self._audit.append(application_id, "browser_opened")
        return state

    def begin_fill(self, application_id: str) -> State:
        return self._machine.transition(application_id, State.FILLING)

    def record_filled(self, application_id: str, field_ids: Sequence[str]) -> None:
        now = self._clock()
        with self._engine.begin() as conn:
            for field_id in field_ids:
                conn.execute(
                    insert(application_events).values(
                        application_id=application_id,
                        event_type="field_filled",
                        at=now,
                        detail={"field_id": field_id},
                    )
                )
        for field_id in field_ids:
            self._audit.append(application_id, "field_filled", meta={"field_id": field_id})

    def finish_fill(self, application_id: str) -> State:
        return self._machine.transition(application_id, State.FILLED_AWAITING_USER)

    def stop(self, application_id: str, state: State, reason: str) -> State:
        result = self._machine.transition(application_id, state, detail={"reason": reason})
        self._audit.append(
            application_id,
            _FINAL_EVENT.get(state, "final_status"),
            meta={"state": state.value},
            values={"reason": reason},
        )
        return result

    def conclude(self, application_id: str, state: State, evidence: str) -> State:
        result = self._machine.transition(application_id, state)
        self._audit.append(
            application_id,
            "final_status",
            meta={"state": state.value},
            values={"evidence": evidence},
        )
        return result

    def resume(self, application_id: str) -> ResumeInfo:
        state = self._machine.state_of(application_id)
        if state in _CRASH_STATES:
            state = self._machine.transition(
                application_id, State.FILLED_AWAITING_USER, detail={"recovered": True}
            )
        return ResumeInfo(state, self._filled(application_id))

    def _filled(self, application_id: str) -> frozenset[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(application_events.c.detail).where(
                    application_events.c.application_id == application_id,
                    application_events.c.event_type == "field_filled",
                )
            ).scalars()
            return frozenset(str(d["field_id"]) for d in rows)

    def _set_hash(self, application_id: str, value: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                update(applications)
                .where(applications.c.application_id == application_id)
                .values(approved_set_hash=value)
            )
