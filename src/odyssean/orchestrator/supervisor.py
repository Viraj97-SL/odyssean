"""The supervisor: plans a run, delegates each job to a tier, and reports (SPEC-006 FR-10).

One run takes a list of jobs. The supervisor writes the task list to the whiteboard, hands each
task to the lowest tier, posts the tier's event, asks the analyser what to do, and repeats until
the task is done, stopped, or handed to the user. Task state is stored after every step, so a
crash loses no decision (NFR-3). The budget bounds how many jobs and attempts one run may spend.

This supervisor is deterministic: it follows the analyser's rules and makes no model call.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from sqlalchemy import insert, update

from odyssean.memory.store import Layer, MemoryStore, SqliteMemoryStore
from odyssean.memory.whiteboard import EntryKind, Whiteboard
from odyssean.orchestrator.analyser import decide
from odyssean.orchestrator.models import Action, Failure, RunReport, TaskReport, Tier, TierEvent
from odyssean.orchestrator.tiers import ApplyTier, ScriptTier
from odyssean.services import apply as service
from odyssean.storage.cv_tables import orch_run, orch_task

SUPERVISOR: Final = "supervisor"
ANALYSER: Final = "analyser"
DEFAULT_MAX_JOBS: Final = 10
DEFAULT_MAX_ATTEMPTS: Final = 4  # per job, across tiers
STATUS_NOT_ATTEMPTED: Final = "not_attempted"
AUDIT_EVENT: Final = "orchestrator_decision"
_FINAL: Final = {
    Action.DONE: "awaiting_approval",
    Action.STOP: "stopped",
    Action.HAND_TO_USER: "needs_you",
}
Clock = Callable[[], datetime]


@dataclass(frozen=True)
class RunBudget:
    max_jobs: int = DEFAULT_MAX_JOBS
    max_attempts_per_job: int = DEFAULT_MAX_ATTEMPTS


@dataclass(frozen=True)
class RunRequest:
    job_ids: Sequence[str]
    max_tier: Tier = Tier.BROWSER
    budget: RunBudget = RunBudget()


class Supervisor:
    def __init__(
        self,
        ctx: service.ApplyContext,
        *,
        tiers: Sequence[ApplyTier] | None = None,
        memory: MemoryStore | None = None,
        clock: Clock = lambda: datetime.now(UTC),
    ) -> None:
        self._ctx = ctx
        self._tiers = {t.tier: t for t in (tiers if tiers is not None else (ScriptTier(),))}
        self._memory = memory or SqliteMemoryStore(ctx.engine, clock=clock)
        self._clock = clock

    async def run(self, request: RunRequest) -> RunReport:
        run_id = uuid.uuid4().hex
        job_ids = list(dict.fromkeys(request.job_ids))
        available = [t for t in self._tiers if t <= request.max_tier]
        self._start(run_id, job_ids, available)
        board = Whiteboard(self._ctx.engine, run_id, clock=self._clock)
        board.post(
            SUPERVISOR,
            EntryKind.PLAN,
            {
                "jobs": job_ids,
                "tiers": [t.value for t in available],
                "max_jobs": request.budget.max_jobs,
            },
        )
        reports = []
        for index, job_id in enumerate(job_ids):
            if index >= request.budget.max_jobs or not available:
                reports.append(self._skip(run_id, job_id, bool(available)))
                continue
            reports.append(await self._work(run_id, board, job_id, available, request.budget))
        report = RunReport(run_id=run_id, tasks=tuple(reports))
        board.post(SUPERVISOR, EntryKind.REPORT, report.model_dump(mode="json"))
        self._finish(run_id, report)
        return report

    async def _work(
        self,
        run_id: str,
        board: Whiteboard,
        job_id: str,
        available: Sequence[Tier],
        budget: RunBudget,
    ) -> TaskReport:
        tier, attempts, on_tier = min(available), 0, 0
        while True:
            attempts, on_tier = attempts + 1, on_tier + 1
            board.post(SUPERVISOR, EntryKind.DELEGATION, {"job_id": job_id, "tier": tier.value})
            event = await self._tiers[tier].attempt(self._ctx, job_id)
            board.post(f"tier{tier.value}", EntryKind.EVENT, event.model_dump(mode="json"))
            decision = decide(event, attempts=on_tier, available=available)
            if decision.action in (Action.RETRY, Action.ESCALATE) and attempts >= (
                budget.max_attempts_per_job
            ):
                decision = decide(
                    event.model_copy(update={"failure": Failure.BUDGET}),
                    attempts=on_tier,
                    available=available,
                )
            board.post(
                ANALYSER, EntryKind.DECISION, {"job_id": job_id, **decision.model_dump(mode="json")}
            )
            self._audit(event, decision.action, decision.reason)
            self._remember(run_id, event)
            if decision.action is Action.ESCALATE and decision.next_tier is not None:
                tier, on_tier = decision.next_tier, 0
            elif decision.action is not Action.RETRY:
                task = TaskReport(
                    job_id=job_id,
                    status=_FINAL[decision.action],
                    tier=event.tier,
                    attempts=attempts,
                    application_id=event.application_id,
                    user_action=_user_action(decision.action, decision.reason, event),
                )
                self._save_task(run_id, task, event.detail)
                return task

    def _skip(self, run_id: str, job_id: str, has_tier: bool) -> TaskReport:
        reason = "budget" if has_tier else "no tier is enabled"
        task = TaskReport(job_id=job_id, status=STATUS_NOT_ATTEMPTED, user_action=reason)
        self._save_task(run_id, task, f"not attempted: {reason}")
        return task

    def _remember(self, run_id: str, event: TierEvent) -> None:
        """Short-term: the latest event per job in this run. Medium-term: what failed, by job."""
        summary = {
            "tier": event.tier.value,
            "outcome": event.outcome.value,
            "failure": None if event.failure is None else event.failure.value,
        }
        self._memory.put(Layer.SHORT, run_id, event.job_id, summary)
        if event.failure is not None:
            self._memory.put(Layer.MEDIUM, "job_failures", event.job_id, summary)

    def _audit(self, event: TierEvent, action: Action, reason: str) -> None:
        self._ctx.audit.append(
            event.application_id,
            AUDIT_EVENT,
            meta={
                "job_id": event.job_id,
                "tier": event.tier.value,
                "outcome": event.outcome.value,
                "failure": None if event.failure is None else event.failure.value,
                "action": action.value,
                "reason": reason,
            },
        )

    def _start(self, run_id: str, job_ids: Sequence[str], available: Sequence[Tier]) -> None:
        goal = {"jobs": list(job_ids), "tiers": [t.value for t in available]}
        with self._ctx.engine.begin() as conn:
            conn.execute(
                insert(orch_run).values(
                    run_id=run_id, status="running", goal=goal, started_at=self._clock()
                )
            )

    def _save_task(self, run_id: str, task: TaskReport, detail: str) -> None:
        with self._ctx.engine.begin() as conn:
            conn.execute(
                insert(orch_task).values(
                    run_id=run_id,
                    job_id=task.job_id,
                    status=task.status,
                    tier=None if task.tier is None else task.tier.value,
                    attempts=task.attempts,
                    application_id=task.application_id,
                    detail=detail,
                    updated_at=self._clock(),
                )
            )

    def _finish(self, run_id: str, report: RunReport) -> None:
        with self._ctx.engine.begin() as conn:
            conn.execute(
                update(orch_run)
                .where(orch_run.c.run_id == run_id)
                .values(
                    status="finished",
                    report=report.model_dump(mode="json"),
                    finished_at=self._clock(),
                )
            )
        self._memory.forget(Layer.SHORT, run_id)


def _user_action(action: Action, reason: str, event: TierEvent) -> str:
    if action is Action.DONE:
        return f"review and approve application {event.application_id}"
    detail = f" ({event.detail})" if event.detail else ""
    return f"{reason}{detail}"
