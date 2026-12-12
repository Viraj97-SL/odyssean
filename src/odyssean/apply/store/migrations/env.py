"""Alembic environment for the apply store: runs on the connection `migrate` hands in."""

from __future__ import annotations

from alembic import context

from odyssean.apply.store.tables import metadata

connection = context.config.attributes.get("connection")
if connection is None:
    raise RuntimeError("run migrations through odyssean.apply.store.migrate")
context.configure(
    connection=connection, target_metadata=metadata, render_as_batch=True, compare_type=True
)
with context.begin_transaction():
    context.run_migrations()
