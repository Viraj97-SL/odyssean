"""SPEC-006 FR-6, FR-9, FR-10, FR-19: the script tier and the supervisor over fake tiers.

No browser, no network, no model: stores are throwaway SQLite files.
"""

from pathlib import Path

from sqlalchemy import select, update

from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.settings import ApplySettings
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings
from odyssean.memory.store import Layer, SqliteMemoryStore
from odyssean.memory.whiteboard import EntryKind, Whiteboard
from odyssean.orchestrator.models import Failure, Outcome, Tier, TierEvent
from odyssean.orchestrator.supervisor import (
    AUDIT_EVENT,
    STATUS_NOT_ATTEMPTED,
    RunBudget,
    RunRequest,
    Supervisor,
)
from odyssean.orchestrator.tiers import ScriptTier
from odyssean.services import apply as service
from odyssean.services.apply_env import ApplyEnvironment, greenhouse_schema_loader
from odyssean.storage.cv_tables import applications, orch_run, orch_task
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job as job_table
from snapshot_helpers import seed_jobs

LEVER_URL = "https://jobs.lever.co/acme/0c1b2a3d-0000-4000-8000-000000000001/apply"


def _environment(*hosts: str) -> ApplyEnvironment:
    async def _unused(url: str) -> object:
        raise AssertionError("the posting must not be fetched")

    def _refuse_browser(spec: object) -> object:
        raise AssertionError("tier 1 must never open a browser")

    return ApplyEnvironment(
        registry=default_registry(),
        allowlist=Allowlist(hosts),
        opener=_refuse_browser,  # type: ignore[arg-type]
        schema_loader=greenhouse_schema_loader,
        fetch_posting=_unused,  # type: ignore[arg-type]
        wait_for_user=lambda session, tick: None,
    )


def _context(tmp_path: Path, apply_url: str = LEVER_URL) -> service.ApplyContext:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    jobs = create_db_engine(settings)
    seed_jobs(jobs, [{"job_id": "j1", "company_name": "Acme Ltd"}])
    with jobs.begin() as conn:
        conn.execute(
            update(job_table).where(job_table.c.job_id == "j1").values(apply_url=apply_url)
        )
    jobs.dispose()
    return service.ApplyContext(
        settings,
        ApplySettings(),
        open_apply_store(settings),
        lambda s, a: _environment("jobs.lever.co"),
    )


class _FakeTier:
    """Replays scripted events; the last one repeats."""

    def __init__(self, tier: Tier, *script: tuple[Outcome, Failure | None]) -> None:
        self.tier = tier
        self._script = list(script)
        self.calls: list[str] = []

    async def attempt(self, ctx: service.ApplyContext, job_id: str) -> TierEvent:
        self.calls.append(job_id)
        outcome, failure = self._script[min(len(self.calls), len(self._script)) - 1]
        return TierEvent(job_id=job_id, tier=self.tier, outcome=outcome, failure=failure)


def _failing(tier: Tier, failure: Failure) -> _FakeTier:
    return _FakeTier(tier, (Outcome.FAILED, failure))


def _kinds(ctx: service.ApplyContext, run_id: str) -> list[tuple[str, EntryKind]]:
    return [(e.author, e.kind) for e in Whiteboard(ctx.engine, run_id).entries()]


async def test_script_tier_reports_why_it_could_not_plan(tmp_path: Path) -> None:
    """FR-6: tier 1 turns each refusal into a coded event and creates no application."""
    ctx = _context(tmp_path)
    tier = ScriptTier()

    no_schema = await tier.attempt(ctx, "j1")
    missing = await tier.attempt(ctx, "nope")

    assert (no_schema.outcome, no_schema.failure) == (Outcome.FAILED, Failure.NO_FORM_SCHEMA)
    assert "no public form schema" in no_schema.detail
    assert missing.failure is Failure.JOB_NOT_FOUND
    with ctx.engine.connect() as conn:
        assert conn.execute(select(applications.c.application_id)).all() == []


async def test_script_tier_reports_a_host_outside_the_allowlist(tmp_path: Path) -> None:
    ctx = _context(tmp_path, "https://careers.example.test/apply/1")
    event = await ScriptTier().attempt(ctx, "j1")
    assert event.failure is Failure.NOT_AUTOMATABLE


async def test_a_task_escalates_tier_by_tier_until_one_succeeds(tmp_path: Path) -> None:
    """FR-9, FR-10 (AC-5, AC-6): 1 fails, 2 fails, 3 plans; each step is on the whiteboard."""
    ctx = _context(tmp_path)
    tiers = [
        _failing(Tier.SCRIPTS, Failure.NO_FORM_SCHEMA),
        _failing(Tier.LLM, Failure.INVALID_OUTPUT),
        _FakeTier(Tier.BROWSER, (Outcome.PLANNED, None)),
    ]

    report = await Supervisor(ctx, tiers=tiers).run(RunRequest(job_ids=["j1"]))

    task = report.tasks[0]
    assert (task.status, task.tier, task.attempts) == ("awaiting_approval", Tier.BROWSER, 3)
    assert [len(t.calls) for t in tiers] == [1, 1, 1]
    step = [
        ("supervisor", EntryKind.DELEGATION),
        ("tier1", EntryKind.EVENT),
        ("analyser", EntryKind.DECISION),
    ]
    kinds = _kinds(ctx, report.run_id)
    assert kinds[0] == ("supervisor", EntryKind.PLAN)
    assert kinds[1:4] == step
    assert kinds[-1] == ("supervisor", EntryKind.REPORT)
    assert len(kinds) == 1 + 3 * 3 + 1


async def test_max_tier_limits_how_far_a_task_can_go(tmp_path: Path) -> None:
    """FR-10: with `max_tier` 1 a tier-1 failure goes to the user; higher tiers are not called."""
    ctx = _context(tmp_path)
    tiers = [
        _failing(Tier.SCRIPTS, Failure.NO_FORM_SCHEMA),
        _FakeTier(Tier.LLM, (Outcome.PLANNED, None)),
    ]

    report = await Supervisor(ctx, tiers=tiers).run(
        RunRequest(job_ids=["j1"], max_tier=Tier.SCRIPTS)
    )

    assert report.tasks[0].status == "needs_you"
    assert "by hand" in report.tasks[0].user_action
    assert tiers[1].calls == []


async def test_a_challenge_stops_the_task_for_the_user_and_no_higher_tier_is_tried(
    tmp_path: Path,
) -> None:
    """FR-15 (AC-12): a challenge at tier 1 is handed over; tiers 2 and 3 never run."""
    ctx = _context(tmp_path)
    tiers = [
        _failing(Tier.SCRIPTS, Failure.CHALLENGE),
        _FakeTier(Tier.LLM, (Outcome.PLANNED, None)),
        _FakeTier(Tier.BROWSER, (Outcome.PLANNED, None)),
    ]

    report = await Supervisor(ctx, tiers=tiers).run(RunRequest(job_ids=["j1"]))

    assert report.tasks[0].status == "needs_you"
    assert "solve the challenge" in report.tasks[0].user_action
    assert [len(t.calls) for t in tiers] == [1, 0, 0]


async def test_a_passing_fault_is_retried_then_the_budget_ends_the_task(tmp_path: Path) -> None:
    """NFR budget: attempts per job are capped; the task stops instead of looping."""
    ctx = _context(tmp_path)
    tiers = [_failing(t, Failure.TRANSIENT) for t in (Tier.SCRIPTS, Tier.LLM, Tier.BROWSER)]

    report = await Supervisor(ctx, tiers=tiers).run(
        RunRequest(job_ids=["j1"], budget=RunBudget(max_attempts_per_job=3))
    )

    assert (report.tasks[0].status, report.tasks[0].attempts) == ("stopped", 3)
    assert [len(t.calls) for t in tiers] == [2, 1, 0]


async def test_jobs_past_the_run_budget_are_reported_as_not_attempted(tmp_path: Path) -> None:
    """FR-10 (AC-7): the final report has one entry per job, including those never tried."""
    ctx = _context(tmp_path)
    tier = _FakeTier(Tier.SCRIPTS, (Outcome.PLANNED, None))

    report = await Supervisor(ctx, tiers=[tier]).run(
        RunRequest(job_ids=["a", "b", "a", "c"], budget=RunBudget(max_jobs=2))
    )

    assert [t.job_id for t in report.tasks] == ["a", "b", "c"]
    assert [t.status for t in report.tasks] == [
        "awaiting_approval",
        "awaiting_approval",
        STATUS_NOT_ATTEMPTED,
    ]
    assert tier.calls == ["a", "b"]
    assert report.count("awaiting_approval") == 2


async def test_the_run_is_stored_audited_and_its_short_memory_cleared(tmp_path: Path) -> None:
    """FR-19, FR-12 (AC-10): run, tasks and each decision are stored; short memory ends."""
    ctx = _context(tmp_path)
    tiers = [_failing(Tier.SCRIPTS, Failure.DUPLICATE)]

    report = await Supervisor(ctx, tiers=tiers).run(RunRequest(job_ids=["j1"]))

    with ctx.engine.connect() as conn:
        run = conn.execute(select(orch_run)).one()
        task = conn.execute(select(orch_task)).one()
    assert (run.run_id, run.status) == (report.run_id, "finished")
    assert run.report["tasks"][0]["status"] == "stopped"
    assert (task.job_id, task.status, task.tier, task.attempts) == ("j1", "stopped", 1, 1)
    records = [r for r in ctx.audit.records() if r.event_type == AUDIT_EVENT]
    assert [r.payload["meta"]["action"] for r in records] == ["stop"]
    assert records[0].payload["meta"]["failure"] == "duplicate"
    assert ctx.audit.verify().ok
    memory = SqliteMemoryStore(ctx.engine)
    assert memory.items(Layer.SHORT, report.run_id) == {}
    assert memory.get(Layer.MEDIUM, "job_failures", "j1") == {
        "tier": 1,
        "outcome": "failed",
        "failure": "duplicate",
    }


async def test_the_default_supervisor_runs_the_real_script_tier(tmp_path: Path) -> None:
    """FR-6, FR-9: with only tier 1 built, a form with no schema goes to the user by hand."""
    ctx = _context(tmp_path)

    report = await Supervisor(ctx).run(RunRequest(job_ids=["j1"]))

    task = report.tasks[0]
    assert (task.status, task.tier, task.attempts) == ("needs_you", Tier.SCRIPTS, 1)
    assert LEVER_URL in task.user_action
