"""FR-22, FR-24, FR-26 (A10): apply tables live in their own store and migrate forward."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, create_engine, insert, inspect, select

from atalanta.apply.store.migrate import APPLY_MIGRATIONS_DIR, upgrade_apply_store
from atalanta.apply.store.tables import applications, metadata
from atalanta.storage import tables as jobs_tables
from atalanta.storage.migrate import current_revision, head_revision, upgrade_to_head

APPLY_TABLES = {"applications", "application_events", "audit_log", "ack"}


@pytest.fixture
def store(tmp_path: Path) -> Engine:
    return create_engine(f"sqlite:///{(tmp_path / 'apply.db').as_posix()}")


def test_empty_db_and_rerun_noop(store: Engine, tmp_path: Path) -> None:
    """FR-22/FR-24: an empty store gets four tables; a rerun keeps the data, no snapshot."""
    first = upgrade_apply_store(store, snapshot_dir=tmp_path / "snap")
    assert first.previous is None
    assert set(inspect(store).get_table_names()) >= APPLY_TABLES
    assert current_revision(store) == head_revision(APPLY_MIGRATIONS_DIR)

    now = datetime(2026, 12, 12, tzinfo=UTC)
    with store.begin() as conn:
        conn.execute(
            insert(applications).values(
                application_id="app-1",
                job_id="job-1",
                employer="Northwind Analytics",
                source_channel="greenhouse",
                ats="greenhouse",
                state="planned",
                created_at=now,
                updated_at=now,
            )
        )
    second = upgrade_apply_store(store, snapshot_dir=tmp_path / "snap")
    assert second.previous == second.current
    assert second.snapshot is None
    with store.connect() as conn:
        assert conn.execute(select(applications.c.application_id)).scalars().all() == ["app-1"]


def test_apply_tables_live_in_cv_store_not_jobs_db(store: Engine, tmp_path: Path) -> None:
    """FR-24: the jobs database never gets apply tables, and the store never gets job tables."""
    upgrade_apply_store(store, snapshot_dir=tmp_path / "snap")
    jobs = create_engine(f"sqlite:///{(tmp_path / 'jobs.db').as_posix()}")
    upgrade_to_head(jobs, snapshot_dir=tmp_path / "snap")
    assert not APPLY_TABLES & set(inspect(jobs).get_table_names())
    assert not set(jobs_tables.metadata.tables) & APPLY_TABLES
    assert not {"job", "raw_posting"} & set(inspect(store).get_table_names())


def test_migrated_schema_matches_table_definitions(store: Engine, tmp_path: Path) -> None:
    """A missing migration for a table change fails here."""
    upgrade_apply_store(store, snapshot_dir=tmp_path / "snap")
    with store.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), metadata) == []
