"""dedup merge audit trail

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "dedup_merge",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("merged_into", sa.String(length=64), nullable=False),
        sa.Column("cluster_id", sa.String(length=64), nullable=False),
        sa.Column("rule", sa.String(length=32), nullable=False),
        sa.Column("similarity", sa.Float(), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["job.job_id"],
            name=op.f("fk_dedup_merge_job_id_job"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["merged_into"],
            ["job.job_id"],
            name=op.f("fk_dedup_merge_merged_into_job"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dedup_merge")),
        sa.UniqueConstraint("job_id", name=op.f("uq_dedup_merge_job_id")),
    )
    op.create_index(op.f("ix_dedup_merge_cluster_id"), "dedup_merge", ["cluster_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_dedup_merge_cluster_id"), table_name="dedup_merge")
    op.drop_table("dedup_merge")
