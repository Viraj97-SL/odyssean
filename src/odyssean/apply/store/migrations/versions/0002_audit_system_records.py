"""audit_log.application_id becomes nullable so cap and config changes can be logged

Revision ID: a0002
Revises: a0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a0002"
down_revision: str | None = "a0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("audit_log", recreate="always") as batch:
        batch.alter_column("application_id", existing_type=sa.String(length=64), nullable=True)


def downgrade() -> None:
    raise NotImplementedError("the apply store migrates forward only")
