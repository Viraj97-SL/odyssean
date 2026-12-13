"""Table definitions (SQLAlchemy Core), three data layers plus reference tables (FR-28).

- raw layer:     `raw_posting` (PII-stripped payload per fetch), `reject`
- clean layer:   `job` (normalised, deduplicated; as-posted structured salary lives here)
- curated layer: `job_enrichment` (derived and versioned, with provenance)
- support:       `run`, `run_lock`, `run_source`, `source_status`, `employer`, `sponsor`

Each layer is rebuildable from the one below, so lower layers never reference upper ones.
`dedup_merge` is the clean layer's merge audit trail (FR-19). The `snapshot_manifest` table of
PLAN-001 section 3 is added by the task that needs it.
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    false,
    true,
)

from odyssean.storage.types import UtcDateTime

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}
MONEY = Numeric(14, 2, asdecimal=True)

metadata = MetaData(naming_convention=NAMING_CONVENTION)

run = Table(
    "run",
    metadata,
    Column("run_id", String(64), primary_key=True),
    Column("started_at", UtcDateTime, nullable=False),
    Column("finished_at", UtcDateTime),
    Column("status", String(32), nullable=False),
    Column("report", JSON),
)

run_lock = Table(  # at most one row: the primary key is pinned to 1, so a second run cannot insert
    "run_lock",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=False),
    Column("run_id", String(64), nullable=False),
    Column("acquired_at", UtcDateTime, nullable=False),
    Column("expires_at", UtcDateTime, nullable=False),  # a crashed run's lock lapses here
    CheckConstraint("id = 1", name="single_row"),
)

run_source = Table(  # one row per (run, source): live progress while fetching, then the outcome
    "run_source",
    metadata,
    Column("run_id", String(64), ForeignKey("run.run_id"), primary_key=True),
    Column("source", String(64), primary_key=True),
    Column("status", String(16), nullable=False),  # pending running ok degraded failed skipped
    Column("pages", Integer, nullable=False, server_default="0"),
    Column("postings", Integer, nullable=False, server_default="0"),
    Column("complete", Boolean, nullable=False, server_default=true()),
    Column("started_at", UtcDateTime),
    Column("finished_at", UtcDateTime),
    Column("error_type", String(64)),
    Column("error_message", Text),
)

source_status = Table(  # latest result per source; history lives in the run reports
    "source_status",
    metadata,
    Column("source_id", String(64), primary_key=True),
    Column("last_run_id", String(64), nullable=False),
    Column("status", String(16), nullable=False),
    Column("last_attempt_at", UtcDateTime, nullable=False),
    Column("last_success_at", UtcDateTime),
    Column("consecutive_failures", Integer, nullable=False, server_default="0"),
    Column("error_type", String(64)),
    Column("error_message", Text),
    Column("counts", JSON),
)

raw_posting = Table(
    "raw_posting",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(64), ForeignKey("run.run_id"), index=True),
    Column("source", String(64), nullable=False),
    Column("source_job_id", String(256), nullable=False),
    Column("fetched_at", UtcDateTime, nullable=False),
    Column("retain_until", UtcDateTime, nullable=False),  # NFR-2 retention
    Column("payload", JSON, nullable=False),  # PII already stripped (FR-15)
    Index("ix_raw_posting_source_job", "source", "source_job_id"),
)

reject = Table(
    "reject",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(64), ForeignKey("run.run_id"), index=True),
    Column("source", String(64), nullable=False),
    Column("source_job_id", String(256)),
    Column("reason", Text, nullable=False),
    Column("rejected_at", UtcDateTime, nullable=False),
    Column("payload", JSON),  # PII-stripped
)

job = Table(
    "job",
    metadata,
    Column("job_id", String(64), primary_key=True),
    Column(
        "raw_posting_id",
        Integer,
        ForeignKey("raw_posting.id", ondelete="SET NULL"),
    ),
    Column("source", String(64), nullable=False),
    Column("source_job_id", String(256), nullable=False),
    Column("source_url", Text, nullable=False),
    Column("apply_url", Text),
    Column("title", Text, nullable=False),
    Column("company_name", Text, nullable=False),
    Column("company_norm", Text, nullable=False, index=True),
    Column("employer_id", String(64), index=True),
    Column("location_raw", Text, nullable=False),
    Column("city", Text),
    Column("region", Text),
    Column("country", String(64)),
    Column("employment_type", String(32)),
    Column("description_text", Text, nullable=False),  # never published
    Column("truncated", Boolean, nullable=False),
    Column("description_hash", String(128), nullable=False),
    Column("salary_min", MONEY),  # as posted, structured fields only
    Column("salary_max", MONEY),
    Column("salary_currency", String(3)),
    Column("salary_period", String(16)),
    Column("posted_at", UtcDateTime),
    Column("first_seen_at", UtcDateTime, nullable=False),
    Column("last_seen_at", UtcDateTime, nullable=False),
    Column("closed_at", UtcDateTime),
    Column("dedup_cluster_id", String(64), nullable=False, index=True),
    Column("is_canonical", Boolean, nullable=False),
    Column("pii_stripped", Boolean, nullable=False),
    Column("schema_version", Integer, nullable=False),
    UniqueConstraint("source", "source_job_id"),
    CheckConstraint("pii_stripped", name="pii_stripped"),  # NFR-2
)

dedup_merge = Table(  # one row per merged-away posting; rebuilt from `job` by every dedup run
    "dedup_merge",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("job_id", String(64), ForeignKey("job.job_id", ondelete="CASCADE"), nullable=False),
    Column("merged_into", String(64), ForeignKey("job.job_id", ondelete="CASCADE"), nullable=False),
    Column("cluster_id", String(64), nullable=False, index=True),  # the final canonical job id
    Column("rule", String(32), nullable=False),  # exact_key or minhash_lsh
    Column("similarity", Float, nullable=False),
    Column("params", JSON, nullable=False),  # the parameters in force for this merge
    UniqueConstraint("job_id"),
)

job_enrichment = Table(
    "job_enrichment",
    metadata,
    Column("job_id", String(64), ForeignKey("job.job_id", ondelete="CASCADE"), primary_key=True),
    Column("role_family", String(32), nullable=False),
    Column("seniority", String(32), nullable=False),
    Column("work_model", String(16), nullable=False),
    Column("salary_source", String(16), nullable=False),
    Column("salary_annual_gbp_min", MONEY),
    Column("salary_annual_gbp_max", MONEY),
    Column("skills", JSON),
    Column("employer_is_licensed_sponsor", Boolean),
    Column("offers_sponsorship", Boolean),
    Column("citizens_only", Boolean),
    Column("is_agency", Boolean, nullable=False, server_default=false()),
    Column("enrichment_version", String(64), nullable=False),
    Column("provenance", JSON, nullable=False),
)

employer = Table(
    "employer",
    metadata,
    Column("employer_id", String(64), primary_key=True),
    Column("name", Text, nullable=False),
    Column("ats_vendor", String(32)),
    Column("board_slug", String(128)),
    Column("companies_house_number", String(16)),
    Column("active", Boolean, nullable=False, server_default=true()),
    UniqueConstraint("ats_vendor", "board_slug"),
)

sponsor = Table(
    "sponsor",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("org_name", Text, nullable=False),
    Column("org_name_norm", Text, nullable=False, index=True),
    Column("town_city", Text),
    Column("county", Text),
    Column("type_rating", Text),
    Column("route", Text),
    Column("register_date", UtcDateTime, nullable=False),
)
