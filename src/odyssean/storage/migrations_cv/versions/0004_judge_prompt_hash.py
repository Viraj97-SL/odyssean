"""judge cache gains the hash of the prompt that produced each score (SPEC-005 FR-29)

Revision ID: 0004_judge_prompt_hash
Revises: 0003_judge_cache

Rows written before this revision get the empty hash, which matches no prompt, so they are
treated as stale and re-scored once.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_judge_prompt_hash"
down_revision: str | None = "0003_judge_cache"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("judge_cache") as batch:
        batch.add_column(
            sa.Column("prompt_hash", sa.String(length=64), nullable=False, server_default="")
        )


def downgrade() -> None:
    raise NotImplementedError("CV store migrations are forward-only")
