"""FR-22, FR-24, FR-26 (A10): apply tables live in the CV store and migrate forward with it."""

from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, insert, inspect, select

from odyssean.apply.store.migrate import open_apply_store
from odyssean.apply.store.tables import applications
from odyssean.config.settings import Settings
from odyssean.storage import tables as jobs_tables
from odyssean.storage.cv_store import cv_store_path, ensure_cv_store, migrate_cv_store
from odyssean.storage.cv_tables import counters, cv_metadata
from odyssean.storage.migrate import (
    CV_MIGRATIONS_DIR,
    current_revision,
    head_revision,
    upgrade_to_head,
)

APPLY_TABLES = {"applications", "application_events", "audit_log", "ack"}


def _settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path / "data")


def test_empty_db_and_rerun_noop(tmp_path: Path) -> None:
    """FR-22/FR-24: an empty CV store gets four apply tables; a rerun keeps data, no snapshot."""
    settings = _settings(tmp_path)
    store = open_apply_store(settings)
    assert set(inspect(store).get_table_names()) >= APPLY_TABLES
    assert current_revision(store) == head_revision(CV_MIGRATIONS_DIR)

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
    second = migrate_cv_store(store, settings)
    assert second.previous == second.current
    assert second.snapshot is None
    with store.connect() as conn:
        assert conn.execute(select(applications.c.application_id)).scalars().all() == ["app-1"]
    store.dispose()


def test_apply_tables_live_in_cv_store_not_jobs_db(tmp_path: Path) -> None:
    """FR-24, T-46: the jobs database never gets apply tables; the CV store file holds them."""
    settings = _settings(tmp_path)
    store = open_apply_store(settings)
    assert cv_store_path(settings).is_file()
    jobs = create_engine(f"sqlite:///{(tmp_path / 'jobs.db').as_posix()}")
    upgrade_to_head(jobs, snapshot_dir=tmp_path / "snap")
    assert not APPLY_TABLES & set(inspect(jobs).get_table_names())
    assert not set(jobs_tables.metadata.tables) & APPLY_TABLES
    assert set(cv_metadata.tables) >= APPLY_TABLES
    assert not {"job", "raw_posting"} & set(inspect(store).get_table_names())
    store.dispose()


def test_migrated_schema_matches_table_definitions(tmp_path: Path) -> None:
    """A missing migration for a table change fails here."""
    store = open_apply_store(_settings(tmp_path))
    with store.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), cv_metadata) == []
    store.dispose()


def test_upgrade_from_the_cv_only_revision_keeps_cv_rows(tmp_path: Path) -> None:
    """NFR-3: a store at the CV-only baseline gains the apply tables, with a pre-migration copy."""
    settings = _settings(tmp_path)
    engine = ensure_cv_store(settings)
    config = Config()
    config.set_main_option("script_location", str(CV_MIGRATIONS_DIR))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
    assert not APPLY_TABLES & set(inspect(engine).get_table_names())
    with engine.begin() as conn:
        conn.execute(insert(counters).values(name="probe", value=3, updated_at=datetime.now(UTC)))
    result = migrate_cv_store(engine, settings)
    assert result.previous == "0001"
    assert result.snapshot is not None
    assert set(inspect(engine).get_table_names()) >= APPLY_TABLES
    with engine.connect() as conn:
        assert conn.execute(select(counters.c.value)).scalars().all() == [3]
    engine.dispose()
