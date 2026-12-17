"""Table definitions of the eval store (FR-15), apart from the jobs and CV metadata.

One `eval_run` row per arm run, carrying the full manifest; one `eval_result` row per metric of
that run; one `llm_call` row per LLM call (FR-29). The store never holds posting or CV text.
"""

from __future__ import annotations

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    Text,
)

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

# Agent runs and the proposals they leave for a human (FR-37). The text of a run lives in its
# transcript file as hashes only; a proposal holds just the validated fields of the proposed
# record (for an employer: name, vendor, slug).
agent_run = Table(
    "agent_run",
    eval_metadata,
    Column("run_id", String(64), primary_key=True),
    Column("agent", String(41), nullable=False),
    Column("runtime", String(32), nullable=False),
    Column("outcome", String(24), nullable=False),  # running until the run ends
    Column("cap", String(16)),
    Column("detail", String(120)),
    Column("steps", Integer, nullable=False),
    Column("llm_calls", Integer, nullable=False),
    Column("tool_calls", Integer, nullable=False),
    Column("tokens", Integer, nullable=False),
    Column("cost_usd", Float, nullable=False),
    Column("created_at", UtcDateTime, nullable=False),
    Column("finished_at", UtcDateTime),
)

proposal = Table(
    "proposal",
    eval_metadata,
    Column("proposal_id", String(64), primary_key=True),
    Column("run_id", String(64), ForeignKey("agent_run.run_id"), nullable=False),
    Column("kind", String(32), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("status", String(16), nullable=False),  # pending | approved | rejected
    Column("created_at", UtcDateTime, nullable=False),
    Column("decided_at", UtcDateTime),
)

llm_call = Table(  # one row per LLM call: ids, hashes, counts and statuses, never content (FR-29)
    "llm_call",
    eval_metadata,
    Column("call_id", String(64), primary_key=True),
    Column("provider", String(32), nullable=False),
    Column("model", String(128), nullable=False),
    Column("prompt_hash", String(64), nullable=False),  # SHA-256 of the prompt file; "" if none
    Column("input_tokens", Integer, nullable=False),
    Column("output_tokens", Integer, nullable=False),
    Column("cost_usd", Float, nullable=False),
    Column("latency_ms", Integer, nullable=False),
    Column("cache_hit", Boolean, nullable=False),
    Column("outcome", String(16), nullable=False),  # ok | error
    Column("error_type", String(64)),  # exception class name only
    Column("created_at", UtcDateTime, nullable=False),
)
