"""SPEC-004 FR-15: `odyssean runs list` and `runs show`."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import insert
from typer.testing import CliRunner

from odyssean.cli import EXIT_HARD_FAILURE, app
from odyssean.config.settings import Settings
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import run, run_event, run_lock, run_source

runner = CliRunner()
T0 = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))


def _seed(tmp_path: Path) -> None:
    assert runner.invoke(app, ["db", "init"]).exit_code == 0
    engine = create_db_engine(Settings(_env_file=None, data_dir=tmp_path / "data"))
    try:
        with engine.begin() as conn:
            conn.execute(
                insert(run),
                [
                    {"run_id": "old", "started_at": T0, "finished_at": T0 + timedelta(seconds=30),
                     "status": "ok"},
                    {"run_id": "new", "started_at": T0 + timedelta(days=7), "finished_at": None,
                     "status": "running"},
                ],
            )  # fmt: skip
            conn.execute(
                insert(run_source).values(
                    run_id="old", source="greenhouse", status="ok", pages=3, postings=120,
                    complete=True, started_at=T0, finished_at=T0 + timedelta(seconds=20),
                )
            )  # fmt: skip
            conn.execute(
                insert(run_event),
                [
                    {"run_id": "old", "at": T0, "kind": "run_started", "source": None,
                     "status": None, "data": None},
                    {"run_id": "old", "at": T0 + timedelta(seconds=1), "kind": "source_finished",
                     "source": "greenhouse", "status": "ok",
                     "data": {"postings": 120, "pages": 3}},
                ],
            )  # fmt: skip
    finally:
        engine.dispose()


def test_list_shows_runs_newest_first_with_totals(tmp_path: Path) -> None:
    _seed(tmp_path)
    result = runner.invoke(app, ["runs", "list"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0].startswith("run id")
    assert lines[1].startswith("new")
    assert "running" in lines[1]
    assert lines[2].startswith("old")
    assert "30.0" in lines[2]
    assert "120" in lines[2]


def test_list_respects_limit(tmp_path: Path) -> None:
    _seed(tmp_path)
    result = runner.invoke(app, ["runs", "list", "--limit", "1"])
    assert "new" in result.output
    assert "old" not in result.output


def test_list_with_no_runs_says_so(tmp_path: Path) -> None:
    assert runner.invoke(app, ["db", "init"]).exit_code == 0
    result = runner.invoke(app, ["runs", "list"])
    assert result.exit_code == 0
    assert "no runs recorded" in result.output


def test_show_prints_sources_and_timeline(tmp_path: Path) -> None:
    _seed(tmp_path)
    result = runner.invoke(app, ["runs", "show", "old"])
    assert result.exit_code == 0, result.output
    assert "Run old: ok" in result.output
    assert "greenhouse" in result.output
    assert "120" in result.output
    assert "run_started" in result.output
    assert "source_finished" in result.output
    assert "postings=120" in result.output


def test_show_works_for_a_run_still_in_progress(tmp_path: Path) -> None:
    _seed(tmp_path)
    result = runner.invoke(app, ["runs", "show", "new"])
    assert result.exit_code == 0
    assert "running" in result.output


def test_show_unknown_run_exits_1(tmp_path: Path) -> None:
    _seed(tmp_path)
    result = runner.invoke(app, ["runs", "show", "nope"])
    assert result.exit_code == EXIT_HARD_FAILURE
    assert "not found" in result.output


def test_commands_on_an_unmigrated_database_exit_1() -> None:
    for args in (["runs", "list"], ["runs", "show", "x"]):
        result = runner.invoke(app, args)
        assert result.exit_code == EXIT_HARD_FAILURE
        assert "not ready" in result.output


def test_unlock_needs_force_and_releases_the_lock(tmp_path: Path) -> None:
    _seed(tmp_path)
    engine = create_db_engine(Settings(_env_file=None, data_dir=tmp_path / "data"))
    try:
        with engine.begin() as conn:
            conn.execute(
                insert(run_lock).values(
                    id=1, run_id="new", acquired_at=T0, expires_at=T0 + timedelta(days=99)
                )
            )
    finally:
        engine.dispose()
    refused = runner.invoke(app, ["runs", "unlock"])
    assert refused.exit_code == EXIT_HARD_FAILURE
    done = runner.invoke(app, ["runs", "unlock", "--force"])
    assert done.exit_code == 0, done.output
    assert "run new" in done.output
    assert "abandoned" in runner.invoke(app, ["runs", "list"]).output
    assert "no run lock" in runner.invoke(app, ["runs", "unlock", "--force"]).output
