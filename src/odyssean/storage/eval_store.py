"""The eval store: a separate, owner-only SQLite file under `data_dir/eval/` (FR-15, NFR-3).

It never shares a file with the jobs database or the CV store, and it is never part of the
snapshot image. Permissions reuse the CV store's helpers; migrations run in their own Alembic
environment (`migrations_eval`) with a backup before any upgrade of a populated store.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from pydantic import SecretStr
from sqlalchemy import Engine, text
from sqlalchemy.engine.url import make_url

from odyssean.config.settings import Settings
from odyssean.domain.errors import ConfigurationError
from odyssean.storage.cv_store import access_summary, is_owner_only, restrict_to_owner
from odyssean.storage.engine import create_db_engine, resolve_database_url
from odyssean.storage.migrate import EVAL_MIGRATIONS_DIR, MigrationResult, upgrade_to_head

EVAL_STORE_DIRNAME: Final = "eval"
EVAL_STORE_FILENAME: Final = "eval_store.db"
EVAL_BACKUP_DIRNAME: Final = "backups"


def eval_store_path(settings: Settings) -> Path:
    """Absolute path of the eval store file."""
    return (settings.data_dir / EVAL_STORE_DIRNAME / EVAL_STORE_FILENAME).resolve()


def ensure_eval_store(settings: Settings) -> Engine:
    """Create the eval store directory and file with owner-only permissions; return an engine."""
    store = eval_store_path(settings)
    url = make_url(resolve_database_url(settings))
    if (
        url.get_backend_name() == "sqlite"
        and url.database
        and Path(url.database).resolve() == store
    ):
        raise ConfigurationError("the jobs database must not be the eval store file")
    store.parent.mkdir(parents=True, exist_ok=True)
    restrict_to_owner(store.parent)
    eval_settings = settings.model_copy(
        update={"database_url": SecretStr(f"sqlite:///{store.as_posix()}")}
    )
    engine = create_db_engine(eval_settings)
    with engine.connect() as conn:  # creates the file inside the already-locked directory
        conn.execute(text("SELECT 1"))
    restrict_to_owner(store)
    if not (is_owner_only(store.parent) and is_owner_only(store)):
        engine.dispose()
        found = f"{access_summary(store.parent)}; {access_summary(store)}"
        raise ConfigurationError(f"could not make the eval store owner-only ({found})")
    return engine


def migrate_eval_store(
    engine: Engine, settings: Settings, *, script_location: Path | None = None
) -> MigrationResult:
    """Bring the eval store to its newest schema (forward-only); back it up first if populated."""
    backups = eval_store_path(settings).parent / EVAL_BACKUP_DIRNAME
    backups.mkdir(parents=True, exist_ok=True)
    restrict_to_owner(backups)
    result = upgrade_to_head(
        engine, snapshot_dir=backups, script_location=script_location or EVAL_MIGRATIONS_DIR
    )
    if result.snapshot is not None:
        restrict_to_owner(result.snapshot)
    return result
