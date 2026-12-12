"""Baseline schema: raw, clean and curated layers plus run, employer and sponsor tables.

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
        "employer",
        sa.Column("employer_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("ats_vendor", sa.String(length=32), nullable=True),
        sa.Column("board_slug", sa.String(length=128), nullable=True),
        sa.Column("companies_house_number", sa.String(length=16), nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.PrimaryKeyConstraint("employer_id", name=op.f("pk_employer")),
        sa.UniqueConstraint(
            "ats_vendor", "board_slug", name=op.f("uq_employer_ats_vendor_board_slug")
        ),
    )
    op.create_table(
        "run",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("report", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_run")),
    )
    op.create_table(
        "sponsor",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("org_name", sa.Text(), nullable=False),
        sa.Column("org_name_norm", sa.Text(), nullable=False),
        sa.Column("town_city", sa.Text(), nullable=True),
        sa.Column("county", sa.Text(), nullable=True),
        sa.Column("type_rating", sa.Text(), nullable=True),
        sa.Column("route", sa.Text(), nullable=True),
        sa.Column("register_date", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sponsor")),
    )
    with op.batch_alter_table("sponsor", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_sponsor_org_name_norm"), ["org_name_norm"], unique=False
        )

    op.create_table(
        "raw_posting",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("source_job_id", sa.String(length=256), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retain_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], ["run.run_id"], name=op.f("fk_raw_posting_run_id_run")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_raw_posting")),
    )
    with op.batch_alter_table("raw_posting", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_raw_posting_run_id"), ["run_id"], unique=False)
        batch_op.create_index(
            "ix_raw_posting_source_job", ["source", "source_job_id"], unique=False
        )

    op.create_table(
        "reject",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("source_job_id", sa.String(length=256), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["run.run_id"], name=op.f("fk_reject_run_id_run")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reject")),
    )
    with op.batch_alter_table("reject", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_reject_run_id"), ["run_id"], unique=False)

    op.create_table(
        "job",
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("raw_posting_id", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("source_job_id", sa.String(length=256), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("apply_url", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("company_name", sa.Text(), nullable=False),
        sa.Column("company_norm", sa.Text(), nullable=False),
        sa.Column("employer_id", sa.String(length=64), nullable=True),
        sa.Column("location_raw", sa.Text(), nullable=False),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("region", sa.Text(), nullable=True),
        sa.Column("country", sa.String(length=64), nullable=True),
        sa.Column("employment_type", sa.String(length=32), nullable=True),
        sa.Column("description_text", sa.Text(), nullable=False),
        sa.Column("truncated", sa.Boolean(), nullable=False),
        sa.Column("description_hash", sa.String(length=128), nullable=False),
        sa.Column("salary_min", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("salary_max", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("salary_currency", sa.String(length=3), nullable=True),
        sa.Column("salary_period", sa.String(length=16), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dedup_cluster_id", sa.String(length=64), nullable=False),
        sa.Column("is_canonical", sa.Boolean(), nullable=False),
        sa.Column("pii_stripped", sa.Boolean(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.CheckConstraint("pii_stripped", name=op.f("ck_job_pii_stripped")),
        sa.ForeignKeyConstraint(
            ["raw_posting_id"],
            ["raw_posting.id"],
            name=op.f("fk_job_raw_posting_id_raw_posting"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("job_id", name=op.f("pk_job")),
        sa.UniqueConstraint("source", "source_job_id", name=op.f("uq_job_source_source_job_id")),
    )
    with op.batch_alter_table("job", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_job_company_norm"), ["company_norm"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_job_dedup_cluster_id"), ["dedup_cluster_id"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_job_employer_id"), ["employer_id"], unique=False)

    op.create_table(
        "job_enrichment",
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("role_family", sa.String(length=32), nullable=False),
        sa.Column("seniority", sa.String(length=32), nullable=False),
        sa.Column("work_model", sa.String(length=16), nullable=False),
        sa.Column("salary_source", sa.String(length=16), nullable=False),
        sa.Column("salary_annual_gbp_min", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("salary_annual_gbp_max", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("skills", sa.JSON(), nullable=True),
        sa.Column("employer_is_licensed_sponsor", sa.Boolean(), nullable=True),
        sa.Column("offers_sponsorship", sa.Boolean(), nullable=True),
        sa.Column("citizens_only", sa.Boolean(), nullable=True),
        sa.Column("is_agency", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("enrichment_version", sa.String(length=64), nullable=False),
        sa.Column("provenance", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["job.job_id"],
            name=op.f("fk_job_enrichment_job_id_job"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("job_id", name=op.f("pk_job_enrichment")),
    )


def downgrade() -> None:
    op.drop_table("job_enrichment")
    with op.batch_alter_table("job", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_job_employer_id"))
        batch_op.drop_index(batch_op.f("ix_job_dedup_cluster_id"))
        batch_op.drop_index(batch_op.f("ix_job_company_norm"))

    op.drop_table("job")
    with op.batch_alter_table("reject", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_reject_run_id"))

    op.drop_table("reject")
    with op.batch_alter_table("raw_posting", schema=None) as batch_op:
        batch_op.drop_index("ix_raw_posting_source_job")
        batch_op.drop_index(batch_op.f("ix_raw_posting_run_id"))

    op.drop_table("raw_posting")
    with op.batch_alter_table("sponsor", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_sponsor_org_name_norm"))

    op.drop_table("sponsor")
    op.drop_table("run")
    op.drop_table("employer")
