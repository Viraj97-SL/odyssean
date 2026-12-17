"""ai_metric: aggregate AI figures exported from the eval store for dashboards

Revision ID: 0007
Revises: 0006

One row per (metric, day, dimension): LLM cost per model and day, judge agreement per arm. The
rows are counts and sums only, never prompts, responses, postings or CV text (SPEC-005 FR-53).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_metric",
        sa.Column("metric", sa.String(length=48), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("dimension", sa.String(length=128), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("n", sa.Integer(), nullable=False),
        sa.Column("exported_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("metric", "day", "dimension", name=op.f("pk_ai_metric")),
    )


def downgrade() -> None:
    op.drop_table("ai_metric")
