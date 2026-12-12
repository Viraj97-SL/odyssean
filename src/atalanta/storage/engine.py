"""Engine factory. SQLite by default (no server); other URLs pass through (PostgreSQL: T18)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine.url import make_url

from atalanta.config.settings import Settings

DATABASE_FILENAME = "atalanta.db"


def resolve_database_url(settings: Settings) -> str:
    """The configured URL, or a SQLite file under the data directory."""
    if settings.database_url is not None:
        return settings.database_url.get_secret_value()
    return f"sqlite:///{(settings.data_dir / DATABASE_FILENAME).resolve().as_posix()}"


def _enable_sqlite_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def create_db_engine(settings: Settings) -> Engine:
    """Create the engine, making the data directory for SQLite and enforcing foreign keys."""
    url = make_url(resolve_database_url(settings))
    is_sqlite = url.get_backend_name() == "sqlite"
    if is_sqlite and url.database:
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url)
    if is_sqlite:
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)
    return engine
