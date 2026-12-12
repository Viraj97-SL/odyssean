"""CV store baseline

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "cv_file",
        sa.Column("cv_id", sa.String(length=64), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("extension", sa.String(length=8), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("stored_path", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("cv_id", name=op.f("pk_cv_file")),
        sa.UniqueConstraint("content_hash", name=op.f("uq_cv_file_content_hash")),
    )
    op.create_table(
        "profile",
        sa.Column("cv_id", sa.String(length=64), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("profile_hash", sa.String(length=128), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["cv_id"],
            ["cv_file.cv_id"],
            name=op.f("fk_profile_cv_id_cv_file"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("cv_id", name=op.f("pk_profile")),
    )
    op.create_table(
        "redacted_text",
        sa.Column("cv_id", sa.String(length=64), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("redactor_version", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["cv_id"],
            ["cv_file.cv_id"],
            name=op.f("fk_redacted_text_cv_id_cv_file"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("cv_id", name=op.f("pk_redacted_text")),
    )
    op.create_table(
        "embedding",
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("cv_id", sa.String(length=64), nullable=True),
        sa.Column("dim", sa.Integer(), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["cv_id"],
            ["cv_file.cv_id"],
            name=op.f("fk_embedding_cv_id_cv_file"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("model_id", "content_hash", name=op.f("pk_embedding")),
    )
    with op.batch_alter_table("embedding") as batch:
        batch.create_index(op.f("ix_embedding_cv_id"), ["cv_id"], unique=False)
    op.create_table(
        "match_run",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("cv_id", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(
            ["cv_id"],
            ["cv_file.cv_id"],
            name=op.f("fk_match_run_cv_id_cv_file"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_match_run")),
    )
    with op.batch_alter_table("match_run") as batch:
        batch.create_index(op.f("ix_match_run_cv_id"), ["cv_id"], unique=False)
    op.create_table(
        "match_result",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("final_score", sa.Float(), nullable=False),
        sa.Column("stage_scores", sa.JSON(), nullable=False),
        sa.Column("ordered_by", sa.String(length=32), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["match_run.run_id"],
            name=op.f("fk_match_result_run_id_match_run"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", "job_id", name=op.f("pk_match_result")),
    )
    with op.batch_alter_table("match_result") as batch:
        batch.create_index("ix_match_result_run_rank", ["run_id", "rank"], unique=False)
    op.create_table(
        "explanation_cache",
        sa.Column("cache_key", sa.String(length=128), nullable=False),
        sa.Column("cv_id", sa.String(length=64), nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["cv_id"],
            ["cv_file.cv_id"],
            name=op.f("fk_explanation_cache_cv_id_cv_file"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("cache_key", name=op.f("pk_explanation_cache")),
    )
    with op.batch_alter_table("explanation_cache") as batch:
        batch.create_index(op.f("ix_explanation_cache_cv_id"), ["cv_id"], unique=False)
    op.create_table(
        "consent",
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("text_version", sa.String(length=32), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("provider", "text_version", name=op.f("pk_consent")),
    )
    op.create_table(
        "counters",
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_counters")),
    )


def downgrade() -> None:
    raise NotImplementedError("CV store migrations are forward-only")
