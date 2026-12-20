"""orchestration and memory tables: orch_run, orch_task, whiteboard_entry, memory_item

Revision ID: 0005_orchestration
Revises: 0004_judge_prompt_hash

SPEC-006 FR-10 to FR-12. Additive only: nothing existing changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from odyssean.storage.types import UtcDateTime

revision: str = "0005_orchestration"
down_revision: str | None = "0004_judge_prompt_hash"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _run_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["run_id"],
        ["orch_run.run_id"],
        name=op.f(f"fk_{table}_run_id_orch_run"),
        ondelete="CASCADE",
    )


def upgrade() -> None:
    op.create_table(
        "orch_run",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("goal", sa.JSON(), nullable=False),
        sa.Column("report", sa.JSON(), nullable=True),
        sa.Column("started_at", UtcDateTime(), nullable=False),
        sa.Column("finished_at", UtcDateTime(), nullable=True),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_orch_run")),
    )
    op.create_table(
        "orch_task",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("tier", sa.Integer(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("application_id", sa.String(length=64), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        _run_fk("orch_task"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_orch_task")),
        sa.UniqueConstraint("run_id", "job_id", name="uq_orch_task_run_job"),
    )
    op.create_table(
        "whiteboard_entry",
        sa.Column("seq", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("author", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("at", UtcDateTime(), nullable=False),
        _run_fk("whiteboard_entry"),
        sa.PrimaryKeyConstraint("seq", name=op.f("pk_whiteboard_entry")),
    )
    op.create_index("ix_whiteboard_entry_run_id", "whiteboard_entry", ["run_id"], unique=False)
    op.create_table(
        "memory_item",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("layer", sa.String(length=8), nullable=False),
        sa.Column("namespace", sa.String(length=96), nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("updated_at", UtcDateTime(), nullable=False),
        sa.Column("expires_at", UtcDateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memory_item")),
        sa.UniqueConstraint("layer", "namespace", "key", name="uq_memory_item_layer_namespace_key"),
    )


def downgrade() -> None:
    raise NotImplementedError("CV store migrations are forward-only")
