"""Table definitions of the eval store (FR-15), apart from the jobs and CV metadata.

One `eval_run` row per arm run, carrying the full manifest; one `eval_result` row per metric of
that run. The store never holds posting or CV text.
"""

from __future__ import annotations

from sqlalchemy import JSON, Column, Float, ForeignKey, Integer, MetaData, String, Table, Text

from odyssean.storage.tables import NAMING_CONVENTION
from odyssean.storage.types import UtcDateTime

eval_metadata = MetaData(naming_convention=NAMING_CONVENTION)

eval_run = Table(
    "eval_run",
    eval_metadata,
    Column("run_id", String(64), primary_key=True),
    Column("experiment", String(32), nullable=False),
    Column("arm", String(64), nullable=False),
    Column("status", String(16), nullable=False),  # ok | skipped
    Column("reason", Text),  # why an arm was skipped
    Column("exp_blob_hash", String(64), nullable=False),
    Column("manifest", JSON, nullable=False),
    Column("per_query", JSON, nullable=False),  # query id -> value of the primary metric
    Column("created_at", UtcDateTime, nullable=False),
)

eval_result = Table(
    "eval_result",
    eval_metadata,
    Column(
        "run_id", String(64), ForeignKey("eval_run.run_id", ondelete="CASCADE"), primary_key=True
    ),
    Column("metric", String(64), primary_key=True),
    Column("value", Float),
    Column("ci_low", Float),
    Column("ci_high", Float),
    Column("n", Integer, nullable=False),
)
