"""Supervisor runs: start one, list them, read one back (SPEC-006 FR-10, FR-19).

`odyssean apply run` and `POST /apply/runs` both call `run_jobs`; `apply runs` / `apply run-show`
and the `/apply/runs` pages both call `list_runs` / `get_run`. The supervisor stores the run, its
tasks and its whiteboard as it goes, so the read functions only query the apply store.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import select

from odyssean.apply.credential_keyring import KeyringCredentialStore
from odyssean.domain.errors import OdysseanError
from odyssean.memory.whiteboard import Entry, Whiteboard
from odyssean.orchestrator.challenge import HumanHandover, Notify
from odyssean.orchestrator.models import RunReport, Tier
from odyssean.orchestrator.supervisor import RunRequest, Supervisor
from odyssean.orchestrator.tier_browser import BrowserTier
from odyssean.orchestrator.tier_llm import LlmTier
from odyssean.orchestrator.tiers import ApplyTier, ScriptTier
from odyssean.services import apply as service
from odyssean.storage.cv_tables import orch_run, orch_task

MAX_JOB_ID_CHARS: Final = 64  # the width of `orch_task.job_id`
_JOB_ID: Final = re.compile(r"\S+")
_LOG: Final = logging.getLogger(__name__)


class RunRequestError(OdysseanError):
    """The list of jobs for a run is empty or holds something that is not a job id."""


class RunNotFoundError(OdysseanError):
    """No stored run has this id."""


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    status: str
    job_count: int
    started_at: datetime
    finished_at: datetime | None


@dataclass(frozen=True)
class StoredTask:
    job_id: str
    status: str
    tier: int | None
    attempts: int
    application_id: str | None
    detail: str
    user_action: str


@dataclass(frozen=True)
class StoredRun:
    run: RunSummary
    tasks: tuple[StoredTask, ...]
    entries: tuple[Entry, ...]


def _checked(job_ids: Sequence[str]) -> list[str]:
    if not job_ids:
        raise RunRequestError("give at least one job id")
    for job_id in job_ids:
        if len(job_id) > MAX_JOB_ID_CHARS or _JOB_ID.fullmatch(job_id) is None:
            raise RunRequestError(
                f"not a job id (1 to {MAX_JOB_ID_CHARS} characters, no spaces): "
                f"{job_id[:MAX_JOB_ID_CHARS]!r}"
            )
    return list(job_ids)


def _log_handover(message: str) -> None:
    """Where a hand-over is announced when the caller gave no way to tell the user."""
    _LOG.warning("apply_run_handover", extra={"handover": message})


def default_tiers(notify: Notify = _log_handover) -> tuple[ApplyTier, ...]:
    """Every shipped tier, lowest first: scripts, LLM mapping, then the live-page reader.

    Tier 3 hands any challenge to the user through `notify` and never tries to get past one.
    """
    browser = BrowserTier(HumanHandover(notify), credentials=KeyringCredentialStore())
    return (ScriptTier(), LlmTier(), browser)


async def run_jobs(
    ctx: service.ApplyContext,
    job_ids: Sequence[str],
    *,
    max_tier: Tier = Tier.BROWSER,
    notify: Notify = _log_handover,
) -> RunReport:
    """Hand the jobs to the supervisor and return its report: one line per job (FR-10)."""
    request = RunRequest(job_ids=_checked(job_ids), max_tier=max_tier)
    return await Supervisor(ctx, tiers=default_tiers(notify)).run(request)


def _summary(row: Any) -> RunSummary:
    goal: Mapping[str, Any] = row.goal or {}
    return RunSummary(
        run_id=row.run_id,
        status=row.status,
        job_count=len(goal.get("jobs", [])),
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


def list_runs(ctx: service.ApplyContext) -> list[RunSummary]:
    """Every stored run, the latest first."""
    query = select(orch_run).order_by(orch_run.c.started_at.desc(), orch_run.c.run_id)
    with ctx.engine.connect() as conn:
        return [_summary(row) for row in conn.execute(query)]


def _user_actions(report: Mapping[str, Any] | None) -> dict[str, str]:
    """What the user must do, per job, from the stored final report (absent after a crash)."""
    tasks = (report or {}).get("tasks", [])
    return {str(t.get("job_id")): str(t.get("user_action") or "") for t in tasks}


def get_run(ctx: service.ApplyContext, run_id: str) -> StoredRun:
    """One run with its tasks and its whiteboard entries in the order they were posted."""
    tasks_query = select(orch_task).where(orch_task.c.run_id == run_id).order_by(orch_task.c.id)
    with ctx.engine.connect() as conn:
        run = conn.execute(select(orch_run).where(orch_run.c.run_id == run_id)).one_or_none()
        if run is None:
            raise RunNotFoundError(f"no such run: {run_id[:MAX_JOB_ID_CHARS]}")
        rows = conn.execute(tasks_query).all()
    actions = _user_actions(run.report)
    tasks = tuple(
        StoredTask(
            job_id=r.job_id,
            status=r.status,
            tier=r.tier,
            attempts=r.attempts,
            application_id=r.application_id,
            detail=r.detail or "",
            user_action=actions.get(r.job_id, ""),
        )
        for r in rows
    )
    entries = tuple(Whiteboard(ctx.engine, run_id).entries())
    return StoredRun(run=_summary(run), tasks=tasks, entries=entries)
