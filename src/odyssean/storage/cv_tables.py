"""Table definitions of the CV store (FR-38, FR-7), kept apart from the jobs `tables.metadata`.

Everything here lives in `data_dir/cv/cv_store.db` and nowhere else. Deleting a CV removes its rows
from every table that carries `cv_id` (FR-7); `consent` and `counters` hold no CV content and
stay. Embeddings are keyed by model id and content hash (FR-17), so a job embedding has no
`cv_id` while a CV embedding does.
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
)

from odyssean.storage.tables import NAMING_CONVENTION
from odyssean.storage.types import UtcDateTime

cv_metadata = MetaData(naming_convention=NAMING_CONVENTION)

_CV_ID = "cv_file.cv_id"

cv_file = Table(
    "cv_file",
    cv_metadata,
    Column("cv_id", String(64), primary_key=True),
    Column("content_hash", String(128), nullable=False, unique=True),
    Column("extension", String(8), nullable=False),
    Column("size_bytes", Integer, nullable=False),
    Column("page_count", Integer),
    Column("stored_path", Text, nullable=False),  # the owner-only copy under data_dir/cv
    Column("created_at", UtcDateTime, nullable=False),
)

profile = Table(
    "profile",
    cv_metadata,
    Column("cv_id", String(64), ForeignKey(_CV_ID, ondelete="CASCADE"), primary_key=True),
    Column("schema_version", Integer, nullable=False),
    Column("profile_hash", String(128), nullable=False),
    Column("data", JSON, nullable=False),  # CandidateProfile; user_facts are kept in the data
    Column("updated_at", UtcDateTime, nullable=False),
)

redacted_text = Table(
    "redacted_text",
    cv_metadata,
    Column("cv_id", String(64), ForeignKey(_CV_ID, ondelete="CASCADE"), primary_key=True),
    Column("text", Text, nullable=False),
    Column("redactor_version", String(64), nullable=False),
    Column("created_at", UtcDateTime, nullable=False),
)

embedding = Table(
    "embedding",
    cv_metadata,
    Column("model_id", String(128), primary_key=True),
    Column("content_hash", String(128), primary_key=True),
    Column("cv_id", String(64), ForeignKey(_CV_ID, ondelete="CASCADE"), index=True),
    Column("dim", Integer, nullable=False),
    Column("vector", LargeBinary, nullable=False),  # float32, little-endian
    Column("created_at", UtcDateTime, nullable=False),
)

match_run = Table(
    "match_run",
    cv_metadata,
    Column("run_id", String(64), primary_key=True),
    Column("cv_id", String(64), ForeignKey(_CV_ID, ondelete="CASCADE"), index=True, nullable=False),
    Column("started_at", UtcDateTime, nullable=False),
    Column("finished_at", UtcDateTime),
    Column("status", String(32), nullable=False),
    Column("manifest", JSON),  # model ids, config and profile hashes, timings; never CV text
)

match_result = Table(
    "match_result",
    cv_metadata,
    Column(
        "run_id", String(64), ForeignKey("match_run.run_id", ondelete="CASCADE"), primary_key=True
    ),
    Column("job_id", String(64), primary_key=True),
    Column("rank", Integer, nullable=False),
    Column("final_score", Float, nullable=False),
    Column("stage_scores", JSON, nullable=False),
    Column("ordered_by", String(32), nullable=False),
    Column("detail", JSON),  # filters applied, gaps, evidence references
    Index("ix_match_result_run_rank", "run_id", "rank"),
)

explanation_cache = Table(
    "explanation_cache",
    cv_metadata,
    Column("cache_key", String(128), primary_key=True),
    Column("cv_id", String(64), ForeignKey(_CV_ID, ondelete="CASCADE"), index=True, nullable=False),
    Column("job_id", String(64), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("created_at", UtcDateTime, nullable=False),
)

judge_cache = Table(  # LLM judge scores by content hash (NFR-5); hashes and numbers, no CV text
    "judge_cache",
    cv_metadata,
    Column("cv_id", String(64), ForeignKey(_CV_ID, ondelete="CASCADE"), primary_key=True),
    Column("cache_key", String(128), primary_key=True),
    Column("score", Float, nullable=False),
    Column("prompt_hash", String(64), nullable=False, server_default=""),  # SHA-256 of the prompt
    Column("created_at", UtcDateTime, nullable=False),
)

job_mark = Table(  # dismiss and save (FR-30); a filter on the list, never a ranking signal
    "job_mark",
    cv_metadata,
    Column("cv_id", String(64), ForeignKey(_CV_ID, ondelete="CASCADE"), primary_key=True),
    Column("job_id", String(64), primary_key=True),
    Column("mark", String(16), nullable=False),
    Column("marked_at", UtcDateTime, nullable=False),
)

consent = Table(  # no CV content (FR-7): survives deletion
    "consent",
    cv_metadata,
    Column("provider", String(64), primary_key=True),
    Column("text_version", String(32), primary_key=True),
    Column("granted_at", UtcDateTime, nullable=False),
    Column("revoked_at", UtcDateTime),
)

counters = Table(  # audit counters (NFR-4): names and integers only
    "counters",
    cv_metadata,
    Column("name", String(64), primary_key=True),
    Column("value", Integer, nullable=False, server_default="0"),
    Column("updated_at", UtcDateTime, nullable=False),
)


# Apply store (SPEC-003 A10): applications and their audit trail live beside the CV data so they
# share its owner-only file, backup directory and migration history (T-46). Audit values are
# hashed by default (FR-22); the chain columns are filled by `apply.audit`.
applications = Table(
    "applications",
    cv_metadata,
    Column("application_id", String(64), primary_key=True),
    Column("job_id", String(64), nullable=False),
    Column("employer", String(256), nullable=False),
    Column("source_channel", String(64), nullable=False),
    Column("ats", String(16), nullable=False),
    Column("state", String(32), nullable=False),
    Column("outcome", String(16)),  # user-recorded only (FR-24)
    Column("notes", Text),
    Column("approved_set_hash", String(64)),
    Column("created_at", UtcDateTime, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
    Index("ix_applications_job_id", "job_id"),
)

application_events = Table(
    "application_events",
    cv_metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column(
        "application_id",
        String(64),
        ForeignKey("applications.application_id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("event_type", String(32), nullable=False),
    Column("from_state", String(32)),
    Column("to_state", String(32)),
    Column("at", UtcDateTime, nullable=False),
    Column("detail", JSON),
    Index("ix_application_events_application_id", "application_id"),
)

audit_log = Table(
    "audit_log",
    cv_metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column(
        "application_id",
        String(64),
        ForeignKey("applications.application_id", ondelete="CASCADE"),
        nullable=True,  # cap and config changes belong to no application
    ),
    Column("event_type", String(32), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("prev_hash", String(64), nullable=False),
    Column("hash", String(64), nullable=False),
    Column("at", UtcDateTime, nullable=False),
    Index("ix_audit_log_application_id", "application_id"),
)

ack = Table(
    "ack",
    cv_metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("notice_version", String(32), nullable=False),
    Column("acknowledged_at", UtcDateTime, nullable=False),
    UniqueConstraint("notice_version", name="uq_ack_notice_version"),
)


# Orchestration and memory (SPEC-006 FR-10 to FR-12). They live in the CV store for the same
# reason as the apply tables: owner-only file, one backup, one migration history. A whiteboard
# entry is written once and never changed; `memory_item` holds the short- and medium-term layers.
orch_run = Table(
    "orch_run",
    cv_metadata,
    Column("run_id", String(64), primary_key=True),
    Column("status", String(16), nullable=False),
    Column("goal", JSON, nullable=False),
    Column("report", JSON),
    Column("started_at", UtcDateTime, nullable=False),
    Column("finished_at", UtcDateTime),
)

orch_task = Table(
    "orch_task",
    cv_metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(64), ForeignKey("orch_run.run_id", ondelete="CASCADE"), nullable=False),
    Column("job_id", String(64), nullable=False),
    Column("status", String(24), nullable=False),
    Column("tier", Integer),
    Column("attempts", Integer, nullable=False),
    Column("application_id", String(64)),
    Column("detail", Text),
    Column("updated_at", UtcDateTime, nullable=False),
    UniqueConstraint("run_id", "job_id", name="uq_orch_task_run_job"),
)

whiteboard_entry = Table(
    "whiteboard_entry",
    cv_metadata,
    Column("seq", Integer, primary_key=True, autoincrement=True),
    Column("run_id", String(64), ForeignKey("orch_run.run_id", ondelete="CASCADE"), nullable=False),
    Column("author", String(32), nullable=False),
    Column("kind", String(24), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("at", UtcDateTime, nullable=False),
    Index("ix_whiteboard_entry_run_id", "run_id"),
)

memory_item = Table(
    "memory_item",
    cv_metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("layer", String(8), nullable=False),
    Column("namespace", String(96), nullable=False),
    Column("key", String(128), nullable=False),
    Column("value", JSON, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
    Column("expires_at", UtcDateTime),
    UniqueConstraint("layer", "namespace", "key", name="uq_memory_item_layer_namespace_key"),
)
