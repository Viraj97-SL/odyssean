"""Run Alembic migrations programmatically (FR-29) with a snapshot before any upgrade.

`upgrade_to_head` is what `odyssean db init` and `db migrate` call. It is idempotent: at head it
does nothing. When a migration is pending on a database that already holds data it first takes a
snapshot (SQLite: a consistent copy via the backup API; PostgreSQL: not done here, use the host's
snapshot or `pg_dump`, which the runbook documents), because migrations are forward-only.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect

logger = logging.getLogger("odyssean.storage")

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
CV_MIGRATIONS_DIR = Path(__file__).parent / "migrations_cv"
EVAL_MIGRATIONS_DIR = Path(__file__).parent / "migrations_eval"
VERSION_TABLE = "alembic_version"


@dataclass(frozen=True)
class MigrationResult:
    previous: str | None  # revision before the call (None for a fresh database)
    current: str  # revision after the call
    snapshot: Path | None  # pre-migrate snapshot, when one was taken


def _config(script_location: Path | None) -> Config:
    config = Config()
    config.set_main_option("script_location", str(script_location or MIGRATIONS_DIR))
    return config


def head_revision(script_location: Path | None = None) -> str:
    head = ScriptDirectory.from_config(_config(script_location)).get_current_head()
    if head is None:
        raise RuntimeError("no migrations found")
    return head


def current_revision(engine: Engine) -> str | None:
    with engine.connect() as conn:
        return MigrationContext.configure(conn).get_current_revision()


def snapshot_sqlite(engine: Engine, directory: Path, *, label: str) -> Path | None:
    """Copy a SQLite database into `directory`; None for other backends."""
    if engine.dialect.name != "sqlite":
        return None
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = directory / f"odyssean-{stamp}-{label}.db"
    raw = engine.raw_connection()
    try:
        source = raw.driver_connection
        if not isinstance(source, sqlite3.Connection):
            return None
        with closing(sqlite3.connect(target)) as destination:
            source.backup(destination)
    finally:
        raw.close()
    return target


def _has_user_tables(engine: Engine) -> bool:
    return bool(set(inspect(engine).get_table_names()) - {VERSION_TABLE})


def upgrade_to_head(
    engine: Engine, *, snapshot_dir: Path, script_location: Path | None = None
) -> MigrationResult:
    """Bring the database to the newest revision; no-op when it is already there."""
    previous = current_revision(engine)
    head = head_revision(script_location)
    if previous is None and _has_user_tables(engine):
        raise RuntimeError(
            "database has tables but is not managed by migrations; refusing to adopt it"
        )
    if previous == head:
        return MigrationResult(previous, head, None)
    snapshot = None
    if previous is not None:
        snapshot = snapshot_sqlite(engine, snapshot_dir, label=f"pre-{head}")
        logger.info("migrating", extra={"from_rev": previous, "to_rev": head})
    config = _config(script_location)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    return MigrationResult(previous, head, snapshot)
