"""Alembic environment: runs against the connection `atalanta.storage.migrate` hands in.

No URL or logging configuration is read here, so secrets stay in settings and the application's
own logging setup is not replaced.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy.engine import Connection

from atalanta.storage.tables import metadata


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=metadata,
        render_as_batch=True,  # SQLite cannot alter columns in place
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("run migrations through atalanta.storage.migrate, not the alembic CLI")
run_migrations(connection)
