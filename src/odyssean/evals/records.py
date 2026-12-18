"""Results records of one arm run, and their storage in the eval store (FR-15, FR-21).

A skipped arm is a record too: every arm appears in the table, with the reason it has no number.
Saving the same record twice replaces it, so a rerun is idempotent.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, delete, insert, select

from odyssean.evals.manifest import RunManifest
from odyssean.storage.eval_tables import eval_result, eval_run

RUN_ID_HASH_CHARS = 12


class MetricValue(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    value: float | None
    ci_low: float | None = None
    ci_high: float | None = None
    n: int


class ArmOutcome(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["ok", "skipped"]
    reason: str | None = None
    metrics: list[MetricValue]
    per_query: dict[str, float] = Field(default_factory=dict)  # query id -> primary metric


class ArmRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    manifest: RunManifest
    outcome: ArmOutcome


def make_run_id(manifest: RunManifest) -> str:
    digest = hashlib.sha256(manifest.model_dump_json().encode("utf-8")).hexdigest()
    return f"{manifest.experiment}-{manifest.arm}-{digest[:RUN_ID_HASH_CHARS]}"


def save_record(engine: Engine, record: ArmRecord) -> None:
    with engine.begin() as conn:
        conn.execute(delete(eval_run).where(eval_run.c.run_id == record.run_id))
        conn.execute(
            insert(eval_run).values(
                run_id=record.run_id,
                experiment=record.manifest.experiment,
                arm=record.manifest.arm,
                status=record.outcome.status,
                reason=record.outcome.reason,
                exp_blob_hash=record.manifest.exp_blob_hash,
                manifest=record.manifest.model_dump(mode="json"),
                per_query=record.outcome.per_query,
                created_at=datetime.now(UTC),
            )
        )
        for metric in record.outcome.metrics:
            conn.execute(
                insert(eval_result).values(
                    run_id=record.run_id,
                    metric=metric.name,
                    value=metric.value,
                    ci_low=metric.ci_low,
                    ci_high=metric.ci_high,
                    n=metric.n,
                )
            )


def load_records(engine: Engine, experiment: str) -> list[ArmRecord]:
    """Every stored record of `experiment`, by arm, oldest first: the last per arm is the latest.

    Run ids are content hashes, so they say nothing about order; `created_at` does.
    """
    with engine.connect() as conn:
        runs = conn.execute(
            select(eval_run)
            .where(eval_run.c.experiment == experiment)
            .order_by(eval_run.c.arm, eval_run.c.created_at, eval_run.c.run_id)
        ).all()
        records: list[ArmRecord] = []
        for run in runs:
            rows = conn.execute(
                select(eval_result)
                .where(eval_result.c.run_id == run.run_id)
                .order_by(eval_result.c.metric)
            ).all()
            metrics = [
                MetricValue(name=r.metric, value=r.value, ci_low=r.ci_low, ci_high=r.ci_high, n=r.n)
                for r in rows
            ]
            records.append(
                ArmRecord(
                    run_id=run.run_id,
                    manifest=RunManifest.model_validate(run.manifest),
                    outcome=ArmOutcome(
                        status=run.status,
                        reason=run.reason,
                        metrics=metrics,
                        per_query=run.per_query,
                    ),
                )
            )
    return records
