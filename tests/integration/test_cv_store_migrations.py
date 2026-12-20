"""FR-38, FR-7, NFR-3 (C05): the CV store has its own forward-only Alembic environment."""

import shutil
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, inspect

from odyssean.config.settings import Settings
from odyssean.storage import tables
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store
from odyssean.storage.cv_tables import cv_metadata
from odyssean.storage.migrate import CV_MIGRATIONS_DIR, current_revision, head_revision

CV_TABLES = {
    "orch_run",  # SPEC-006: orchestration and memory tables
    "orch_task",
    "whiteboard_entry",
    "memory_item",
    "applications",
    "application_events",
    "audit_log",
    "ack",
    "cv_file",
    "profile",
    "redacted_text",
    "embedding",
    "match_run",
    "match_result",
    "explanation_cache",
    "job_mark",
    "judge_cache",
    "consent",
    "counters",
}


def _settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path / "data")


def _snapshots(tmp_path: Path) -> list[Path]:
    return sorted((tmp_path / "data" / "cv" / "backups").glob("*.db"))


def test_empty_db_and_rerun_noop(tmp_path: Path) -> None:
    """FR-38: an empty CV store migrates to head; a re-run changes nothing and copies nothing."""
    settings = _settings(tmp_path)
    engine = ensure_cv_store(settings)
    first = migrate_cv_store(engine, settings)
    assert first.previous is None
    assert first.current == head_revision(CV_MIGRATIONS_DIR)
    assert set(inspect(engine).get_table_names()) >= CV_TABLES
    second = migrate_cv_store(engine, settings)
    assert second.previous == second.current == current_revision(engine)
    assert second.snapshot is None
    assert _snapshots(tmp_path) == []
    engine.dispose()


def test_cv_tables_never_in_the_jobs_metadata(tmp_path: Path) -> None:
    """FR-38, T-38: no CV table is declared in the jobs schema, and none in the CV schema twice."""
    assert not CV_TABLES & set(tables.metadata.tables)
    assert set(cv_metadata.tables) == CV_TABLES


def test_migrated_schema_matches_table_definitions(tmp_path: Path) -> None:
    """The migration must not drift from `storage.cv_tables`."""
    settings = _settings(tmp_path)
    engine = ensure_cv_store(settings)
    migrate_cv_store(engine, settings)
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), cv_metadata) == []
    engine.dispose()


def _with_extra_revision(tmp_path: Path) -> Path:
    location = tmp_path / "migrations_cv_next"
    shutil.copytree(CV_MIGRATIONS_DIR, location, ignore=shutil.ignore_patterns("__pycache__"))
    head = head_revision(CV_MIGRATIONS_DIR)
    (location / "versions" / "9999_next.py").write_text(
        "from alembic import op\n"
        "import sqlalchemy as sa\n"
        f"revision = '9999'\ndown_revision = '{head}'\nbranch_labels = None\ndepends_on = None\n"
        "def upgrade() -> None:\n"
        "    op.create_table('probe', sa.Column('x', sa.Integer(), nullable=False))\n"
        "def downgrade() -> None:\n    pass\n",
        encoding="utf-8",
    )
    return location


def test_backup_before_migrate(tmp_path: Path) -> None:
    """NFR-3: a pending migration on a populated store first copies it, owner-only."""
    settings = _settings(tmp_path)
    engine: Engine = ensure_cv_store(settings)
    migrate_cv_store(engine, settings)
    result = migrate_cv_store(engine, settings, script_location=_with_extra_revision(tmp_path))
    assert result.previous != result.current == "9999"
    assert result.snapshot is not None
    assert result.snapshot.is_file()
    assert _snapshots(tmp_path) == [result.snapshot]
    assert "probe" in inspect(engine).get_table_names()
    engine.dispose()
