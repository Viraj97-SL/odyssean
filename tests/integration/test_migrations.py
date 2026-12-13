"""FR-29 (AC-29): Alembic baseline, idempotent `db migrate`, and the pre-migrate snapshot."""

import os
import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, insert, inspect, select, text
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.storage.migrate import (
    MIGRATIONS_DIR,
    current_revision,
    head_revision,
    snapshot_sqlite,
    upgrade_to_head,
)
from odyssean.storage.tables import metadata, run

TABLES = {"raw_posting", "job", "job_enrichment", "reject", "run", "employer", "sponsor"}


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    return db_engine


def test_empty_db_and_rerun_noop(engine: Engine, tmp_path: Path) -> None:
    """AC-29: migrate on an empty database creates the schema; re-running changes nothing."""
    first = upgrade_to_head(engine, snapshot_dir=tmp_path / "snapshots")
    assert first.previous is None
    assert first.current == head_revision()
    assert set(inspect(engine).get_table_names()) >= TABLES
    assert current_revision(engine) == head_revision()

    with engine.begin() as conn:
        conn.execute(
            insert(run).values(
                run_id="r1", started_at=datetime(2026, 12, 12, tzinfo=UTC), status="ok"
            )
        )
    second = upgrade_to_head(engine, snapshot_dir=tmp_path / "snapshots")
    assert second.previous == second.current == head_revision()
    assert second.snapshot is None
    with engine.connect() as conn:
        assert conn.execute(select(run.c.run_id)).scalars().all() == ["r1"]


def test_migrated_schema_matches_table_definitions(engine: Engine, tmp_path: Path) -> None:
    """The baseline must not drift from `storage.tables` (a missing migration fails here)."""
    upgrade_to_head(engine, snapshot_dir=tmp_path / "snapshots")
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), metadata)
    assert diff == []


def test_fresh_database_gets_no_snapshot(engine: Engine, tmp_path: Path) -> None:
    result = upgrade_to_head(engine, snapshot_dir=tmp_path / "snapshots")
    assert result.snapshot is None
    assert not (tmp_path / "snapshots").exists()


def test_unmanaged_tables_are_refused(engine: Engine, tmp_path: Path) -> None:
    """A database with tables but no migration history is not silently adopted."""
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE run (run_id TEXT)"))
    with pytest.raises(RuntimeError, match="not managed"):
        upgrade_to_head(engine, snapshot_dir=tmp_path / "snapshots")


def test_snapshot_sqlite_is_a_consistent_copy(engine: Engine, tmp_path: Path) -> None:
    """The pre-migrate snapshot is a readable copy of the database."""
    upgrade_to_head(engine, snapshot_dir=tmp_path / "snapshots")
    with engine.begin() as conn:
        conn.execute(
            insert(run).values(
                run_id="r9", started_at=datetime(2026, 12, 12, tzinfo=UTC), status="ok"
            )
        )
    copy = snapshot_sqlite(engine, tmp_path / "snapshots", label="test")
    if engine.dialect.name != "sqlite":  # PostgreSQL: the host's snapshot or pg_dump, not ours
        assert copy is None
        return
    assert copy is not None
    assert copy.parent == tmp_path / "snapshots"
    with closing(sqlite3.connect(copy)) as db:
        assert db.execute("SELECT run_id FROM run").fetchall() == [("r9",)]


def test_pending_migration_on_existing_data_takes_a_snapshot(
    engine: Engine, tmp_path: Path
) -> None:
    """FR-29 rollback path: when a migration is pending on a populated DB, snapshot first."""
    snapshots = tmp_path / "snapshots"
    upgrade_to_head(engine, snapshot_dir=snapshots)
    with engine.begin() as conn:
        conn.execute(
            insert(run).values(
                run_id="r2", started_at=datetime(2026, 12, 12, tzinfo=UTC), status="ok"
            )
        )
    scripts = tmp_path / "scripts"
    shutil.copytree(MIGRATIONS_DIR, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    head = head_revision()  # the test migration goes on top of whatever the real head is
    (scripts / "versions" / "9999_test.py").write_text(
        f'revision = "9999"\ndown_revision = "{head}"\n'
        "import sqlalchemy as sa\nfrom alembic import op\n"
        "def upgrade():\n    op.add_column('run', sa.Column('note', sa.Text()))\n"
        "def downgrade():\n    pass\n",
        encoding="utf-8",
    )
    result = upgrade_to_head(engine, snapshot_dir=snapshots, script_location=scripts)
    assert (result.previous, result.current) == (head, "9999")
    assert "note" in {c["name"] for c in inspect(engine).get_columns("run")}
    if engine.dialect.name != "sqlite":  # PostgreSQL: the host's snapshot or pg_dump, not ours
        assert result.snapshot is None
        return
    assert result.snapshot is not None
    with closing(sqlite3.connect(result.snapshot)) as db:
        assert db.execute("SELECT run_id FROM run").fetchall() == [("r2",)]
        assert "note" not in [row[1] for row in db.execute("PRAGMA table_info(run)")]


runner = CliRunner()


@pytest.fixture
def _cli_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))


@pytest.mark.usefixtures("_cli_env")
def test_cli_db_init_and_migrate_are_idempotent() -> None:
    """AC-29: `db init` then `db migrate` (twice) all exit 0."""
    for command in (["db", "init"], ["db", "migrate"], ["db", "migrate"]):
        result = runner.invoke(app, command)
        assert result.exit_code == 0, result.output
    assert "up to date" in result.output


def test_run_source_table_is_created_and_downgrades(engine: Engine, tmp_path: Path) -> None:
    """SPEC-004 FR-12: migration 0004 adds `run_source`; downgrading to 0003 removes it."""
    from alembic import command
    from alembic.config import Config

    upgrade_to_head(engine, snapshot_dir=tmp_path / "snapshots")
    assert "run_source" in inspect(engine).get_table_names()
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0003")
    assert "run_source" not in inspect(engine).get_table_names()
    upgrade_to_head(engine, snapshot_dir=tmp_path / "snapshots")
    assert "run_source" in inspect(engine).get_table_names()
