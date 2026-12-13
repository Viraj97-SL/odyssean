"""FR-32, FR-33 (T57): `ingest`, `process`, `run` and `report last` on SQLite and recorded web."""

import json
import os
from pathlib import Path

import pytest
from sqlalchemy import func, select
from typer.testing import CliRunner

from conftest import FakeTime
from odyssean.cli import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL, app, wiring
from odyssean.config.settings import Settings
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job, job_enrichment, raw_posting, run, sponsor
from web_fixtures import RecordedWeb

runner = CliRunner()
GREENHOUSE = ["employers", "add", "Larkspur AI", "--vendor", "greenhouse", "--slug", "larkspur"]
PERSONIO = ["employers", "add", "Beispiel", "--vendor", "personio", "--slug", "beispiel"]


@pytest.fixture(autouse=True)
def _home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))


def _serve(monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime, web: RecordedWeb) -> None:
    monkeypatch.setattr(wiring, "make_http_client", lambda _s: web.client(fake_time))


def _ready() -> None:
    assert runner.invoke(app, ["db", "init"]).exit_code == 0
    assert runner.invoke(app, GREENHOUSE).exit_code == 0


def _count(table: object, tmp_path: Path) -> int:
    engine = create_db_engine(Settings(_env_file=None, data_dir=tmp_path / "data"))
    try:
        with engine.connect() as conn:
            return conn.execute(select(func.count()).select_from(table)).scalar_one()  # type: ignore[arg-type]
    finally:
        engine.dispose()


def test_ingest_stores_raw_and_clean_and_prints_the_summary(
    monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime, tmp_path: Path
) -> None:
    """FR-33: the summary lists every source; the raw and clean layers are filled."""
    _ready()
    _serve(monkeypatch, fake_time, RecordedWeb())
    result = runner.invoke(app, ["ingest", "--source", "greenhouse"])
    assert result.exit_code == 0, result.output
    assert "greenhouse" in result.output
    assert _count(raw_posting, tmp_path) > 0
    assert _count(job, tmp_path) > 0
    assert _count(job_enrichment, tmp_path) == 0  # ingest stops after normalising


def test_run_executes_every_stage_and_report_last_prints_it(
    monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime, tmp_path: Path
) -> None:
    """FR-33: `run` enriches, refreshes the sponsor register, and `report last` shows the run."""
    _ready()
    _serve(monkeypatch, fake_time, RecordedWeb())
    result = runner.invoke(app, ["run"])
    assert result.exit_code == 0, result.output
    assert "Stage enrich" in result.output
    assert _count(job_enrichment, tmp_path) > 0
    assert _count(sponsor, tmp_path) > 0
    assert "LLM: 0 calls" in result.output
    last = runner.invoke(app, ["report", "last"])
    assert last.exit_code == 0
    assert "Stage dedup" in last.output
    as_json = runner.invoke(app, ["report", "last", "--json"])
    assert '"llm_calls": 0' in as_json.output


def test_personio_tenant_hosts_come_from_the_employer_registry(
    monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime
) -> None:
    """T35 follow-up: Personio is built with the employers, so its tenant host is reachable."""
    _ready()
    assert runner.invoke(app, PERSONIO).exit_code == 0
    web = RecordedWeb()
    _serve(monkeypatch, fake_time, web)
    result = runner.invoke(app, ["ingest", "--source", "personio"])
    assert result.exit_code == 0, result.output
    assert any("beispiel.jobs.personio.de" in url for url in web.requests)


def test_dry_run_fetches_and_stores_nothing(
    monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime, tmp_path: Path
) -> None:
    _ready()
    _serve(monkeypatch, fake_time, RecordedWeb())
    result = runner.invoke(app, ["run", "--dry-run", "--source", "greenhouse"])
    assert result.exit_code == 0, result.output
    assert "dry run: nothing was stored" in result.output
    assert _count(raw_posting, tmp_path) == 0
    assert _count(run, tmp_path) == 0


def test_process_rebuilds_from_raw_offline(
    monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime, tmp_path: Path
) -> None:
    """AC-28 via the CLI: after ingest, `process` needs no network and fills the curated layer."""
    _ready()
    web = RecordedWeb()
    _serve(monkeypatch, fake_time, web)
    runner.invoke(app, ["ingest", "--source", "greenhouse"])
    seen = len(web.requests)
    result = runner.invoke(app, ["process", "--from", "raw"])
    assert result.exit_code == 0, result.output
    assert "enriched" in result.output
    assert len(web.requests) == seen
    assert _count(job_enrichment, tmp_path) > 0
    assert runner.invoke(app, ["process", "--from", "clean"]).exit_code == 0


def test_process_rejects_an_unknown_layer() -> None:
    assert runner.invoke(app, ["process", "--from", "curated"]).exit_code == 2


def test_requesting_a_blocked_source_exits_3_and_unknown_exits_2() -> None:
    """FR-5 via the CLI: refused before anything runs."""
    _ready()
    assert runner.invoke(app, ["ingest", "--source", "linkedin"]).exit_code == EXIT_POLICY_REFUSAL
    assert runner.invoke(app, ["ingest", "--source", "nope"]).exit_code == 2


def test_commands_before_db_init_explain_what_to_do() -> None:
    for command in (["ingest"], ["run"], ["process"], ["report", "last"]):
        result = runner.invoke(app, command)
        assert result.exit_code == EXIT_HARD_FAILURE, command
        assert "db migrate" in result.output


def test_report_last_without_a_run_exits_one() -> None:
    assert runner.invoke(app, ["db", "init"]).exit_code == 0
    result = runner.invoke(app, ["report", "last"])
    assert result.exit_code == EXIT_HARD_FAILURE
    assert "no run report" in result.output


def test_exit_code_follows_the_policy_flags(
    monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime
) -> None:
    """T28 follow-up: a degraded or partly failed run exits 0 unless the flags say otherwise."""
    _ready()
    broken = RecordedWeb(broken_hosts=frozenset({"hn.algolia.com"}))
    _serve(monkeypatch, fake_time, broken)
    args = ["ingest", "--source", "greenhouse", "--source", "hn_whos_hiring"]
    assert runner.invoke(app, args).exit_code == 0
    assert runner.invoke(app, [*args, "--fail-on-source-failure"]).exit_code == EXIT_HARD_FAILURE
    degraded = RecordedWeb(broken_hosts=frozenset({"boards-api.greenhouse.io"}))
    _serve(monkeypatch, fake_time, degraded)
    one = ["ingest", "--source", "greenhouse", "--source", "hn_whos_hiring", "--fail-on-degraded"]
    assert runner.invoke(app, one).exit_code == EXIT_HARD_FAILURE


def test_resume_of_an_unknown_run_exits_one(
    monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime
) -> None:
    """SPEC-004 FR-4: `--resume` names a run that does not exist: a clear error, exit 1."""
    _ready()
    _serve(monkeypatch, fake_time, RecordedWeb())
    result = runner.invoke(app, ["run", "--resume", "nope", "--source", "greenhouse"])
    assert result.exit_code == EXIT_HARD_FAILURE
    assert "does not exist" in result.output


def test_run_logs_progress_at_info_through_the_cli(
    monkeypatch: pytest.MonkeyPatch, fake_time: FakeTime
) -> None:
    """Logging used to be configured nowhere, so INFO lines vanished and a run looked dead."""
    _ready()
    _serve(monkeypatch, fake_time, RecordedWeb())
    result = runner.invoke(app, ["run", "--source", "greenhouse"])
    assert result.exit_code == 0, result.output
    entries = [json.loads(line) for line in result.stderr.splitlines() if line.startswith('{"ts"')]
    pipeline_lines = [e for e in entries if e["logger"] == "odyssean.pipeline"]
    started = [e for e in pipeline_lines if e["message"] == "source started"]
    assert [(e["level"], e["source"]) for e in started] == [("INFO", "greenhouse")]
    assert all(e["run_id"] for e in pipeline_lines)
