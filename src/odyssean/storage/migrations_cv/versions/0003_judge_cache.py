"""LLM judge score cache per CV, keyed by content hash (C55 follow-up, NFR-5)

Revision ID: 0003_judge_cache
Revises: 0002

On feat/SPEC-003-assisted-apply revision "0003" is the apply tables. When the two branches are
merged, change `down_revision` below to "0003" so this one chains after it (single head).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_judge_cache"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "judge_cache",
        sa.Column("cv_id", sa.String(length=64), nullable=False),
        sa.Column("cache_key", sa.String(length=128), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["cv_id"],
            ["cv_file.cv_id"],
            name=op.f("fk_judge_cache_cv_id_cv_file"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("cv_id", "cache_key", name=op.f("pk_judge_cache")),
    )


def downgrade() -> None:
    raise NotImplementedError("CV store migrations are forward-only")
