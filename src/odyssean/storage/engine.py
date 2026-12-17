"""Engine factory: SQLite by default (no server), PostgreSQL through the `postgres` extra (FR-29).

A plain `postgresql://` or `postgres://` URL (what hosts such as Railway provide) is mapped to the
pure-Python pg8000 driver; a URL that names a driver explicitly is left alone. SQLite gets
foreign keys switched on.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine.url import URL, make_url

from odyssean.config.settings import Settings
from odyssean.domain.errors import ConfigurationError

DATABASE_FILENAME = "odyssean.db"
POOL_RECYCLE_SECONDS: Final = 300  # server-side idle limits on hosted Postgres are often shorter
POSTGRES_DRIVER: Final = "postgresql+pg8000"
_PLAIN_POSTGRES: Final = frozenset({"postgres", "postgresql"})


def resolve_database_url(settings: Settings) -> str:
    """The configured URL, or a SQLite file under the data directory."""
    if settings.database_url is not None:
        return settings.database_url.get_secret_value()
    return f"sqlite:///{(settings.data_dir / DATABASE_FILENAME).resolve().as_posix()}"


def sqlalchemy_url(url: str) -> URL:
    """Parse `url`, mapping plain PostgreSQL URLs onto the pg8000 driver."""
    parsed = make_url(url)
    if parsed.drivername in _PLAIN_POSTGRES:
        return parsed.set(drivername=POSTGRES_DRIVER)
    return parsed


def _enable_sqlite_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def create_db_engine(settings: Settings) -> Engine:
    """Create the engine, making the data directory for SQLite and enforcing foreign keys."""
    url = sqlalchemy_url(resolve_database_url(settings))
    is_sqlite = url.get_backend_name() == "sqlite"
    if is_sqlite and url.database:
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    # A pooled connection can sit idle for a whole source deadline while a slow source fetches;
    # a hosted database may drop it meanwhile. Pre-ping replaces a dead one before it is used.
    pool_options: dict[str, Any] = (
        {} if is_sqlite else {"pool_pre_ping": True, "pool_recycle": POOL_RECYCLE_SECONDS}
    )
    try:
        engine = create_engine(url, **pool_options)
    except ImportError as exc:  # the URL is deliberately not echoed: it may hold a password
        raise ConfigurationError(
            f"the {url.drivername} database driver is not installed; "
            "install the extra with `uv sync --extra postgres`"
        ) from exc
    if is_sqlite:
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)
    return engine
