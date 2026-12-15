"""Eval store: agent_run and proposal (SPEC-005 FR-37, PLAN-005 L60).

Revision ID: e0003
Revises: e0001

NOTE FOR MERGE: this lane was cut before e0002 (`llm_call`, observability lane) existed. At merge
set `down_revision` to "e0002" so the chain is e0001 -> e0002 -> e0003.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e0003"
down_revision: str | None = "e0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_run",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("agent", sa.String(length=41), nullable=False),
        sa.Column("runtime", sa.String(length=32), nullable=False),
        sa.Column("outcome", sa.String(length=24), nullable=False),
        sa.Column("cap", sa.String(length=16), nullable=True),
        sa.Column("detail", sa.String(length=120), nullable=True),
        sa.Column("steps", sa.Integer(), nullable=False),
        sa.Column("llm_calls", sa.Integer(), nullable=False),
        sa.Column("tool_calls", sa.Integer(), nullable=False),
        sa.Column("tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_agent_run")),
    )
    op.create_table(
        "proposal",
        sa.Column("proposal_id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"], ["agent_run.run_id"], name=op.f("fk_proposal_run_id_agent_run")
        ),
        sa.PrimaryKeyConstraint("proposal_id", name=op.f("pk_proposal")),
    )


def downgrade() -> None:
    raise NotImplementedError("eval store migrations are forward-only")
