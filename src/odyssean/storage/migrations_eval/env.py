"""Alembic environment of the eval store: its own history, its own metadata (FR-15).

Like the CV environment it runs on the connection `odyssean.storage.migrate` hands in.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy.engine import Connection

from odyssean.storage.eval_tables import eval_metadata


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=eval_metadata,
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("run migrations through odyssean.storage.eval_store, not the alembic CLI")
run_migrations(connection)
