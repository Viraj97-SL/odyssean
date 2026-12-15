"""A read-only database handle for the MCP server (FR-47, T-64).

SQLite is opened with `mode=ro` plus `PRAGMA query_only`; PostgreSQL sessions are set to
read-only transactions. The handle never creates a database or a directory. The CV store is a
separate file this module has no path to (SPEC-005 FR-47).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine.url import make_url

from odyssean.config.settings import Settings
from odyssean.domain.errors import ConfigurationError
from odyssean.storage.engine import resolve_database_url, sqlalchemy_url


def _sqlite_query_only(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA query_only=ON")
    cursor.close()


def _postgres_read_only(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
    cursor.close()
    dbapi_connection.commit()


def _open_sqlite(database: str | None) -> Engine:
    if not database or not Path(database).is_file():
        raise ConfigurationError("the SQLite database does not exist; run `odyssean db init`")
    uri = f"sqlite:///file:{quote(Path(database).resolve().as_posix(), safe='/:')}?mode=ro&uri=true"
    engine = create_engine(uri)
    event.listen(engine, "connect", _sqlite_query_only)
    return engine


def open_readonly_engine(settings: Settings) -> Engine:
    """An engine on the configured jobs database that cannot write."""
    url = sqlalchemy_url(resolve_database_url(settings))
    if url.get_backend_name() == "sqlite":
        return _open_sqlite(url.database)
    try:
        engine = create_engine(make_url(url), pool_pre_ping=True)
    except ImportError as exc:
        raise ConfigurationError(
            "the database driver is not installed; install the `postgres` extra"
        ) from exc
    event.listen(engine, "connect", _postgres_read_only)
    return engine
