"""SPEC-006 FR-10, FR-19 (AC-7): starting a supervisor run and reading stored runs back.

No browser, no network, no model: stores are throwaway SQLite files and tier 1 never gets past
its own refusals here.
"""

from pathlib import Path

import pytest
from sqlalchemy import update

from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.settings import ApplySettings
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings
from odyssean.memory.whiteboard import EntryKind
from odyssean.orchestrator.models import Tier
from odyssean.orchestrator.supervisor import AUDIT_EVENT, DEFAULT_MAX_JOBS, STATUS_NOT_ATTEMPTED
from odyssean.services import apply as service
from odyssean.services import apply_run
from odyssean.services.apply_env import ApplyEnvironment, greenhouse_schema_loader
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job as job_table
from snapshot_helpers import seed_jobs

LEVER_URL = "https://jobs.lever.co/acme/0c1b2a3d-0000-4000-8000-000000000001/apply"


def _environment() -> ApplyEnvironment:
    async def _unused(url: str) -> object:
        raise AssertionError("the posting must not be fetched")

    def _refuse_browser(spec: object) -> object:
        raise AssertionError("tier 1 must never open a browser")

    return ApplyEnvironment(
        registry=default_registry(),
        allowlist=Allowlist(("jobs.lever.co",)),
        opener=_refuse_browser,  # type: ignore[arg-type]
        schema_loader=greenhouse_schema_loader,
        fetch_posting=_unused,  # type: ignore[arg-type]
        wait_for_user=lambda session, tick: None,
    )


@pytest.fixture
def ctx(tmp_path: Path) -> service.ApplyContext:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    jobs = create_db_engine(settings)
    seed_jobs(jobs, [{"job_id": "j1", "company_name": "Acme Ltd"}])
    with jobs.begin() as conn:
        conn.execute(
            update(job_table).where(job_table.c.job_id == "j1").values(apply_url=LEVER_URL)
        )
    jobs.dispose()
    return service.ApplyContext(
        settings, ApplySettings(), open_apply_store(settings), lambda s, a: _environment()
    )


async def test_run_jobs_returns_the_supervisors_report(ctx: service.ApplyContext) -> None:
    """FR-10: one report line per job with status, tier, attempts and what the user must do."""
    report = await apply_run.run_jobs(ctx, ["j1", "nope"], max_tier=Tier.SCRIPTS)

    first, second = report.tasks
    assert (first.job_id, first.status, first.tier, first.attempts) == (
        "j1",
        "needs_you",
        Tier.SCRIPTS,
        1,
    )
    assert LEVER_URL in first.user_action
    assert (second.job_id, second.status) == ("nope", "stopped")
    assert report.run_id


async def test_run_jobs_writes_each_decision_to_the_audit_log(ctx: service.ApplyContext) -> None:
    """FR-19: a run started through the service is audited and the chain still verifies."""
    await apply_run.run_jobs(ctx, ["j1"], max_tier=Tier.SCRIPTS)

    records = [r for r in ctx.audit.records() if r.event_type == AUDIT_EVENT]
    assert [r.payload["meta"]["job_id"] for r in records] == ["j1"]
    assert ctx.audit.verify().ok


async def test_jobs_past_the_budget_are_listed_as_not_attempted(ctx: service.ApplyContext) -> None:
    """FR-10 (AC-7): jobs the budget does not cover are in the report and in the stored run."""
    job_ids = [f"job-{n}" for n in range(DEFAULT_MAX_JOBS + 1)]

    report = await apply_run.run_jobs(ctx, job_ids, max_tier=Tier.SCRIPTS)

    assert report.count(STATUS_NOT_ATTEMPTED) == 1
    stored = apply_run.get_run(ctx, report.run_id)
    last = stored.tasks[-1]
    assert (last.job_id, last.status, last.user_action) == (
        job_ids[-1],
        STATUS_NOT_ATTEMPTED,
        "budget",
    )


@pytest.mark.parametrize("job_ids", [[], ["  "], ["x" * 65], ["ok", "bad id"]])
async def test_run_jobs_refuses_bad_job_ids(ctx: service.ApplyContext, job_ids: list[str]) -> None:
    """FR-10: the goal is validated at the boundary; nothing is stored for a refused request."""
    with pytest.raises(apply_run.RunRequestError):
        await apply_run.run_jobs(ctx, job_ids, max_tier=Tier.SCRIPTS)
    assert apply_run.list_runs(ctx) == []


async def test_get_run_returns_tasks_and_the_whiteboard_in_order(
    ctx: service.ApplyContext,
) -> None:
    """FR-10, FR-19: the stored run has its tasks, their user actions and the full timeline."""
    report = await apply_run.run_jobs(ctx, ["j1"], max_tier=Tier.SCRIPTS)

    stored = apply_run.get_run(ctx, report.run_id)

    assert (stored.run.run_id, stored.run.status, stored.run.job_count) == (
        report.run_id,
        "finished",
        1,
    )
    assert stored.run.finished_at is not None
    task = stored.tasks[0]
    assert (task.job_id, task.status, task.tier, task.attempts) == ("j1", "needs_you", 1, 1)
    assert task.user_action == report.tasks[0].user_action
    assert "no public form schema" in task.detail
    assert [e.kind for e in stored.entries] == [
        EntryKind.PLAN,
        EntryKind.DELEGATION,
        EntryKind.EVENT,
        EntryKind.DECISION,
        EntryKind.REPORT,
    ]
    assert [e.seq for e in stored.entries] == sorted(e.seq for e in stored.entries)


async def test_list_runs_is_newest_first(ctx: service.ApplyContext) -> None:
    """FR-10: every stored run is listed, the latest first."""
    assert apply_run.list_runs(ctx) == []
    older = await apply_run.run_jobs(ctx, ["j1"], max_tier=Tier.SCRIPTS)
    newer = await apply_run.run_jobs(ctx, ["j1", "nope"], max_tier=Tier.SCRIPTS)

    runs = apply_run.list_runs(ctx)

    assert [r.run_id for r in runs] == [newer.run_id, older.run_id]
    assert [r.job_count for r in runs] == [2, 1]


def test_get_run_raises_for_an_unknown_run(ctx: service.ApplyContext) -> None:
    """FR-10: an unknown run id is a domain error, not an empty page."""
    with pytest.raises(apply_run.RunNotFoundError, match="no such run"):
        apply_run.get_run(ctx, "nope")
