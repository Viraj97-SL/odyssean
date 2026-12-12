"""Replay the labelled postings through the real offline pipeline and measure it (FR-34, T74).

Stages 1, 3 and 6 need a pipeline to measure, not just rules: the sanity attribute postings go
through `normalise_postings` into a throwaway SQLite database, then `process_offline` rebuilds
clean, dedup and curated layers from raw. A fixed share of the replay is deliberately malformed
(blank title) so schema-valid % is not trivially 100. Time comes from an injected clock, so a
test can make the timings deterministic; the report flags them `volatile` regardless.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import Engine, func, insert, select

from atalanta.config.settings import Settings
from atalanta.domain.raw import RawPosting
from atalanta.metrics.functions import field_completeness
from atalanta.metrics.golden import GoldenItem
from atalanta.normalise.store import normalise_postings
from atalanta.pipeline.stages import process_offline
from atalanta.storage.engine import create_db_engine
from atalanta.storage.tables import job, job_enrichment, metadata, run

Clock = Callable[[], float]
REPLAY_SOURCE: Final = "replay"
REPLAY_RUN_ID: Final = "baseline-replay"
FETCHED_AT: Final = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
BAD_EVERY: Final = 7  # every 7th posting is replayed again with a blank title
QUERY_REPEATS: Final = 20
COMPLETENESS_FIELDS: Final = (
    "title",
    "company_name",
    "location_raw",
    "description_text",
    "city",
    "region",
    "country",
    "salary_min",
    "salary_max",
    "posted_at",
    "apply_url",
)


@dataclass(frozen=True)
class ReplayResult:
    """What the replay measured."""

    expected_ids: frozenset[str]
    found_ids: frozenset[str]
    postings: int
    jobs: int
    completeness: dict[str, float | None]
    reprocess_seconds: float
    query_ms: tuple[float, ...]


def replay_postings(items: list[GoldenItem]) -> tuple[list[RawPosting], frozenset[str]]:
    """Raw postings for the items (plus the malformed ones) and the ids that are valid."""
    postings: list[RawPosting] = []
    valid: set[str] = set()
    for index, item in enumerate(items):
        fields: Mapping[str, Any] = item.input
        base = {
            "source": REPLAY_SOURCE,
            "fetched_at": FETCHED_AT,
            "title": str(fields.get("title", "")),
            "company_name": str(fields.get("company", "")),
            "location_raw": str(fields.get("location", "")),
            "description": str(fields.get("description", "")),
        }
        postings.append(
            RawPosting(
                source_job_id=item.item_id,
                source_url=f"https://example.com/replay/{item.item_id}",
                **base,
            )
        )
        valid.add(item.item_id)
        if index % BAD_EVERY == BAD_EVERY - 1:
            bad = {**base, "title": ""}
            postings.append(
                RawPosting(
                    source_job_id=f"{item.item_id}-bad",
                    source_url=f"https://example.com/replay/{item.item_id}-bad",
                    **bad,
                )
            )
    return postings, frozenset(valid)


def _completeness(engine: Engine) -> dict[str, float | None]:
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(select(job)).mappings()]
    return field_completeness(rows, COMPLETENESS_FIELDS)


def _queries() -> list[Any]:
    """The fixed query set whose latency is reported (aggregates the snapshot will run)."""
    return [
        select(job.c.city, func.count()).group_by(job.c.city),
        select(job_enrichment.c.role_family, func.count()).group_by(job_enrichment.c.role_family),
        select(job_enrichment.c.seniority, func.count())
        .select_from(job.join(job_enrichment, job.c.job_id == job_enrichment.c.job_id))
        .where(job.c.is_canonical)
        .group_by(job_enrichment.c.seniority),
        select(func.count()).select_from(job).where(job.c.closed_at.is_(None)),
    ]


def time_queries(engine: Engine, clock: Clock, repeats: int = QUERY_REPEATS) -> tuple[float, ...]:
    """Milliseconds for each execution of each fixed query."""
    timings: list[float] = []
    with engine.connect() as conn:
        for query in _queries():
            for _ in range(repeats):
                start = clock()
                conn.execute(query).all()
                timings.append((clock() - start) * 1000)
    return tuple(timings)


def seed_replay(engine: Engine, settings: Settings, postings: list[RawPosting]) -> None:
    """Create the schema and normalise `postings` into raw, clean and reject."""
    metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id=REPLAY_RUN_ID, started_at=FETCHED_AT, status="ok"))
        normalise_postings(
            conn,
            REPLAY_RUN_ID,
            postings,
            description_max_chars=settings.description_max_chars,
            raw_retention_days=settings.raw_retention_days,
        )


def run_replay(items: list[GoldenItem], settings: Settings, clock: Clock) -> ReplayResult:
    """Load the items, rebuild every layer from raw (timed), then read the metrics back."""
    postings, valid = replay_postings(items)
    with tempfile.TemporaryDirectory(prefix="atalanta-baseline-") as tmp:
        engine = create_db_engine(
            settings.model_copy(update={"data_dir": Path(tmp), "database_url": None})
        )
        try:
            seed_replay(engine, settings, postings)
            start = clock()
            result = process_offline(engine, settings, "raw", frozenset({REPLAY_SOURCE}))
            elapsed = clock() - start
            with engine.connect() as conn:
                found = frozenset(conn.execute(select(job.c.source_job_id)).scalars())
            return ReplayResult(
                expected_ids=valid,
                found_ids=found,
                postings=len(postings),
                jobs=result.normalised,
                completeness=_completeness(engine),
                reprocess_seconds=elapsed,
                query_ms=time_queries(engine, clock),
            )
        finally:
            engine.dispose()
