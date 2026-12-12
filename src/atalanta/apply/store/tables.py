"""Apply store tables (A10): `applications`, `application_events`, `audit_log`, `ack`.

Deliberately a separate `MetaData` from `atalanta.storage.tables`: nothing here may appear in the
jobs database. Audit values are hashed by default (FR-22); the chain columns are filled by A11.
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
)

from atalanta.storage.tables import NAMING_CONVENTION
from atalanta.storage.types import UtcDateTime

metadata = MetaData(naming_convention=NAMING_CONVENTION)

applications = Table(
    "applications",
    metadata,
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
    metadata,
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
    metadata,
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
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("notice_version", String(32), nullable=False),
    Column("acknowledged_at", UtcDateTime, nullable=False),
    UniqueConstraint("notice_version", name="uq_ack_notice_version"),
)
