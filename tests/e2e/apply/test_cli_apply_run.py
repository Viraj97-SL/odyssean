"""SPEC-006 FR-10, FR-19 (AC-7): `odyssean apply run`, `apply runs` and `apply run-show`.

Every test runs against a throwaway data directory. Tier 1 is the real script tier over an
injected environment whose browser and posting fetch raise if touched, so nothing leaves the
machine and no browser opens.
"""

import os
import re
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import update
from typer.testing import CliRunner

from odyssean.apply.ack import NOTICE_VERSION, AckStore
from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.store.migrate import open_apply_store
from odyssean.cli import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL, EXIT_USAGE, app
from odyssean.cli import apply as cli_apply
from odyssean.config.settings import Settings, load_settings
from odyssean.orchestrator.models import Tier
from odyssean.orchestrator.supervisor import DEFAULT_MAX_JOBS
from odyssean.services import apply_env, apply_run
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job as job_table
from snapshot_helpers import seed_jobs

runner = CliRunner()
JOB_ID = "job-lv01"
LEVER_URL = "https://jobs.lever.co/acme/0c1b2a3d-0000-4000-8000-000000000001/apply"
RUN_COMMANDS = {
    "run": ["run", JOB_ID],
    "runs": ["runs"],
    "run-show": ["run-show", "run-x"],
}


def _run(*args: str) -> Any:
    return runner.invoke(app, ["apply", *args])


def _factory(settings: Settings, apply_settings: Any) -> apply_env.ApplyEnvironment:
    async def _unused(url: str) -> object:
        raise AssertionError("the posting must not be fetched")

    def _refuse_browser(spec: object) -> object:
        raise AssertionError("tier 1 must never open a browser")

    return apply_env.ApplyEnvironment(
        registry=default_registry(),
        allowlist=Allowlist(("jobs.lever.co",)),
        opener=_refuse_browser,  # type: ignore[arg-type]
        schema_loader=apply_env.greenhouse_schema_loader,
        fetch_posting=_unused,  # type: ignore[arg-type]
        wait_for_user=lambda session, tick: None,
    )


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "data"
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(directory))
    monkeypatch.chdir(tmp_path)
    return directory


@pytest.fixture
def ready(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The feature on, the notice accepted, and one job whose form has no public schema."""
    monkeypatch.setenv("ODYSSEAN_FEATURES_ASSISTED_APPLY", "true")
    settings = load_settings()
    jobs = create_db_engine(settings)
    seed_jobs(jobs, [{"job_id": JOB_ID, "company_name": "Northwind Ltd"}])
    with jobs.begin() as conn:
        conn.execute(
            update(job_table).where(job_table.c.job_id == JOB_ID).values(apply_url=LEVER_URL)
        )
    jobs.dispose()
    engine = open_apply_store(settings)
    try:
        AckStore(engine).acknowledge(NOTICE_VERSION)
    finally:
        engine.dispose()
    monkeypatch.setattr(cli_apply, "build_environment", _factory)
    return data_dir


def _run_id(output: str) -> str:
    found = re.search(r"run id: (\S+)", output)
    assert found, output
    return found.group(1)


def test_run_commands_have_help_and_pass_the_same_gate(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-10: the run commands are documented and refused (exit 3) until the flag and notice."""
    group_help = _run("--help").output
    for name, args in RUN_COMMANDS.items():
        assert name in group_help
        assert _run(name, "--help").exit_code == 0, name
        off = _run(*args)
        assert off.exit_code == EXIT_POLICY_REFUSAL, name
        assert "feature disabled" in off.output, name
    assert not data_dir.exists()  # a disabled feature touches nothing

    monkeypatch.setenv("ODYSSEAN_FEATURES_ASSISTED_APPLY", "true")
    for name, args in RUN_COMMANDS.items():
        refused = _run(*args)
        assert refused.exit_code == EXIT_POLICY_REFUSAL, name
        assert "acknowledge" in refused.output, name


def test_run_prints_one_line_per_job_and_the_run_id(ready: Path) -> None:
    """FR-10: status, tier, attempts and what the user must do, per job; then the run id."""
    result = _run("run", JOB_ID, "nope", "--max-tier", "1")

    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    first = next(line for line in lines if line.startswith(JOB_ID))
    assert "needs_you" in first
    assert "tier 1" in first
    assert "attempts 1" in first
    assert LEVER_URL in first
    second = next(line for line in lines if line.startswith("nope"))
    assert "stopped" in second
    assert f"run-show {_run_id(result.output)}" in result.output


def test_run_reports_jobs_the_budget_did_not_cover(ready: Path) -> None:
    """FR-10 (AC-7): a job past the run budget is printed as not attempted: budget."""
    job_ids = [f"job-{n}" for n in range(DEFAULT_MAX_JOBS + 1)]

    result = _run("run", *job_ids, "--max-tier", "1")

    assert result.exit_code == 0, result.output
    last = next(line for line in result.output.splitlines() if line.startswith(job_ids[-1]))
    assert "not_attempted" in last
    assert "budget" in last
    assert "tier -" in last


def test_run_passes_max_tier_to_the_service(ready: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-10: `--max-tier` bounds the run; without it every tier is allowed."""
    seen: list[Tier] = []
    original = apply_run.run_jobs

    async def spy(ctx: Any, job_ids: Any, *, max_tier: Tier, **rest: Any) -> Any:
        seen.append(max_tier)
        return await original(ctx, job_ids, max_tier=max_tier, **rest)

    monkeypatch.setattr(apply_run, "run_jobs", spy)

    assert _run("run", JOB_ID, "--max-tier", "2").exit_code == 0
    assert _run("run", JOB_ID).exit_code == 0

    assert seen == [Tier.LLM, Tier.BROWSER]


def test_run_usage_errors(ready: Path) -> None:
    """FR-10: no job id or a tier outside 1 to 3 is a usage error; a bad id is a failure."""
    assert _run("run").exit_code == EXIT_USAGE
    assert _run("run", JOB_ID, "--max-tier", "4").exit_code == EXIT_USAGE
    assert _run("run", JOB_ID, "--max-tier", "0").exit_code == EXIT_USAGE
    bad = _run("run", "x" * 65)
    assert bad.exit_code == EXIT_HARD_FAILURE
    assert "not a job id" in bad.output


def test_runs_lists_stored_runs_newest_first(ready: Path) -> None:
    """FR-10: `apply runs` lists every run; an empty store says how to start one."""
    empty = _run("runs")
    assert empty.exit_code == 0
    assert "no runs yet" in empty.output

    older = _run_id(_run("run", JOB_ID, "--max-tier", "1").output)
    newer = _run_id(_run("run", JOB_ID, "nope", "--max-tier", "1").output)

    listed = _run("runs")
    assert listed.exit_code == 0
    lines = listed.output.splitlines()
    assert [line.split()[0] for line in lines] == [newer, older]
    assert "finished" in lines[0]
    assert "2 job(s)" in lines[0]


def test_run_show_prints_tasks_and_the_whiteboard_timeline(ready: Path) -> None:
    """FR-10, FR-19: the stored tasks, then every whiteboard entry in order."""
    run_id = _run_id(_run("run", JOB_ID, "--max-tier", "1").output)

    shown = _run("run-show", run_id)

    assert shown.exit_code == 0, shown.output
    assert f"run id: {run_id}" in shown.output
    task = next(line for line in shown.output.splitlines() if line.startswith(JOB_ID))
    assert "needs_you" in task
    assert LEVER_URL in task
    kinds = re.findall(r"^\s*\d+\s+\S+\s+\S+\s+(\S+)\s+(\S+)", shown.output, flags=re.MULTILINE)
    assert kinds == [
        ("supervisor", "plan"),
        ("supervisor", "delegation"),
        ("tier1", "event"),
        ("analyser", "decision"),
        ("supervisor", "report"),
    ]
    assert '"failure": "no_form_schema"' in shown.output


def test_run_show_fails_for_an_unknown_run(ready: Path) -> None:
    """FR-10: an unknown run id exits 1 with a clear message."""
    unknown = _run("run-show", "nope")
    assert unknown.exit_code == EXIT_HARD_FAILURE
    assert "no such run" in unknown.output
