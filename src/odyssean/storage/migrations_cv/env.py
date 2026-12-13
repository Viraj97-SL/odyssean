"""Alembic environment of the CV store: its own history, its own metadata (FR-38).

Like the jobs environment it runs on the connection `odyssean.storage.migrate` hands in.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy.engine import Connection

from odyssean.storage.cv_tables import cv_metadata


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=cv_metadata,
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("run migrations through odyssean.storage.cv_store, not the alembic CLI")
run_migrations(connection)
