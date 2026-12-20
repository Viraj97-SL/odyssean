"""LangGraph `ApplyFlow` prototype (EXP-017, A62). Optional extra `apply-langgraph` only.

Not wired into the CLI or the service layer: the hand-written flow stays the default. Every
protocol call runs one invocation of a small compiled graph (`transition` then a conditional
`record` step). The store remains the single source of truth, so a restart rebuilds the graph and
continues; no LangGraph checkpointer is used (it would be a second, competing state store).
Importing this module without the extra raises a clear `ImportError`.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Final, TypedDict

try:
    from langgraph.graph import END, START, StateGraph
except ImportError as exc:  # pragma: no cover - exercised only without the extra
    raise ImportError(
        "LangGraphFlow needs the optional extra: uv sync --extra apply-langgraph"
    ) from exc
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
_CRASH_STATES: Final = frozenset({State.OPENING, State.FILLING})


class _Step(TypedDict, total=False):
    kind: str
    app_id: str
    target: State
    expected: State
    detail: dict[str, Any]
    text: str
    who: str
    result: State


class LangGraphFlow:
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
        self._graph = self._build()

    def _build(self) -> Any:
        graph = StateGraph(_Step)
        graph.add_node("transition", self._transition)  # type: ignore[call-overload, unused-ignore]
        graph.add_node("record", self._record)  # type: ignore[call-overload, unused-ignore]
        graph.add_edge(START, "transition")
        graph.add_conditional_edges(
            "transition", lambda s: "record" if s["kind"] != "plain" else END
        )
        graph.add_edge("record", END)
        return graph.compile()

    def _transition(self, step: _Step) -> _Step:
        result = self._machine.transition(
            step["app_id"],
            step["target"],
            expected=step.get("expected"),
            detail=step.get("detail"),
        )
        return {"result": result}

    def _record(self, step: _Step) -> _Step:
        app_id, kind, text = step["app_id"], step["kind"], step.get("text", "")
        if kind == "approve":
            self._set_hash(app_id, text)
            who = step.get("who", USER_ACTOR)
            self._audit.append(app_id, "approval", meta=approval_meta(text, who))
        elif kind == "invalidate":
            self._set_hash(app_id, None)
            self._audit.append(app_id, "flag", meta={"reason": "approval_invalidated"})
        elif kind == "open":
            self._audit.append(app_id, "browser_opened")
        elif kind in ("stop", "conclude"):
            state = step["target"]
            event = _FINAL_EVENT.get(state, "final_status") if kind == "stop" else "final_status"
            self._audit.append(
                app_id,
                event,
                meta={"state": state.value},
                values={("reason" if kind == "stop" else "evidence"): text},
            )
        return {}

    def _run(self, app_id: str, target: State, kind: str = "plain", **extra: Any) -> State:
        out = self._graph.invoke({"kind": kind, "app_id": app_id, "target": target, **extra})
        return State(out["result"])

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
        return self._run(application_id, State.AWAITING_APPROVAL)

    def approve(
        self, application_id: str, approved_set_hash: str, *, who: str = USER_ACTOR
    ) -> State:
        return self._run(
            application_id,
            State.APPROVED,
            "approve",
            expected=State.AWAITING_APPROVAL,
            text=approved_set_hash,
            who=who,
        )

    def invalidate_approval(self, application_id: str) -> State:
        return self._run(application_id, State.AWAITING_APPROVAL, "invalidate")

    def open_browser(self, application_id: str) -> State:
        return self._run(application_id, State.OPENING, "open")

    def begin_fill(self, application_id: str) -> State:
        return self._run(application_id, State.FILLING)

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
        return self._run(application_id, State.FILLED_AWAITING_USER)

    def stop(self, application_id: str, state: State, reason: str) -> State:
        return self._run(application_id, state, "stop", detail={"reason": reason}, text=reason)

    def conclude(self, application_id: str, state: State, evidence: str) -> State:
        return self._run(application_id, state, "conclude", text=evidence)

    def resume(self, application_id: str) -> ResumeInfo:
        state = self._machine.state_of(application_id)
        if state in _CRASH_STATES:
            state = self._run(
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
