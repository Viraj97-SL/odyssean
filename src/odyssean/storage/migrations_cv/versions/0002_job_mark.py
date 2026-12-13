"""Dismiss and save marks per CV and job (C57, FR-30)

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "job_mark",
        sa.Column("cv_id", sa.String(length=64), nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("mark", sa.String(length=16), nullable=False),
        sa.Column("marked_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["cv_id"],
            ["cv_file.cv_id"],
            name=op.f("fk_job_mark_cv_id_cv_file"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("cv_id", "job_id", name=op.f("pk_job_mark")),
    )


def downgrade() -> None:
    raise NotImplementedError("CV store migrations are forward-only")
