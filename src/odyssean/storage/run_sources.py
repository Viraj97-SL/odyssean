"""The per-run, per-source ledger (`run_source`): live progress while fetching, then the outcome.

Every write is its own short transaction, so another connection (for example `odyssean runs
show` in a second terminal) sees progress while a source is still being fetched, and a crash
keeps everything committed so far. Statuses are plain strings so this module stays below the
pipeline layer; they match `SourceStatus` plus the two in-flight states.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import Connection, Engine, delete, insert, select, update

from odyssean.storage.tables import raw_posting, run_source

PENDING: Final = "pending"
RUNNING: Final = "running"
FINISHED_STATUSES: Final = frozenset({"ok", "degraded", "skipped"})  # kept when a run resumes
MAX_ERROR_MESSAGE_CHARS: Final = 500


@dataclass(frozen=True)
class SourceRow:
    """One `run_source` row."""

    run_id: str
    source: str
    status: str
    pages: int
    postings: int
    complete: bool
    started_at: datetime | None
    finished_at: datetime | None
    error_type: str | None
    error_message: str | None

    @property
    def duration_seconds(self) -> float:
        if self.started_at is None or self.finished_at is None:
            return 0.0
        return max(0.0, (self.finished_at - self.started_at).total_seconds())


def register_sources(engine: Engine, run_id: str, sources: Sequence[str]) -> None:
    """Create a `pending` row for each source that has none yet for this run."""
    with engine.begin() as conn:
        known = set(
            conn.execute(select(run_source.c.source).where(run_source.c.run_id == run_id))
            .scalars()
            .all()
        )
        fresh = [s for s in sources if s not in known]
        if fresh:
            conn.execute(
                insert(run_source),
                [{"run_id": run_id, "source": s, "status": PENDING} for s in fresh],
            )


def mark_running(engine: Engine, run_id: str, source: str, at: datetime) -> None:
    _update(
        engine,
        run_id,
        source,
        status=RUNNING,
        started_at=at,
        finished_at=None,
        pages=0,
        postings=0,
        complete=True,
        error_type=None,
        error_message=None,
    )


def record_progress(
    conn: Connection, run_id: str, source: str, *, pages: int, postings: int
) -> None:
    """Update the counters inside the caller's transaction (the batch write)."""
    conn.execute(
        update(run_source)
        .where(run_source.c.run_id == run_id, run_source.c.source == source)
        .values(pages=pages, postings=postings)
    )


def finish_source(
    engine: Engine,
    run_id: str,
    source: str,
    *,
    status: str,
    at: datetime,
    pages: int,
    postings: int,
    complete: bool,
    error_type: str | None = None,
    error_message: str | None = None,
    started_at: datetime | None = None,
) -> None:
    values: dict[str, object] = {
        "status": status,
        "finished_at": at,
        "pages": pages,
        "postings": postings,
        "complete": complete,
        "error_type": error_type,
        "error_message": (error_message or "")[:MAX_ERROR_MESSAGE_CHARS] or None,
    }
    if started_at is not None:
        values["started_at"] = started_at
    _update(engine, run_id, source, **values)


def _update(engine: Engine, run_id: str, source: str, **values: object) -> None:
    with engine.begin() as conn:
        result = conn.execute(
            update(run_source)
            .where(run_source.c.run_id == run_id, run_source.c.source == source)
            .values(**values)
        )
        if result.rowcount != 1:
            conn.execute(insert(run_source).values(run_id=run_id, source=source, **values))


def load_sources(engine: Engine, run_id: str) -> list[SourceRow]:
    """Every source row of a run, ordered by source id."""
    with engine.connect() as conn:
        rows = conn.execute(
            select(run_source).where(run_source.c.run_id == run_id).order_by(run_source.c.source)
        ).mappings()
        return [SourceRow(**row) for row in rows]


def reset_sources(engine: Engine, run_id: str, sources: Collection[str]) -> int:
    """Forget a source's partial fetch so it can be fetched again: delete its raw rows for this
    run and set it back to `pending`. Returns the number of raw rows removed."""
    if not sources:
        return 0
    removed = 0
    with engine.begin() as conn:
        for source in sources:
            result = conn.execute(
                delete(raw_posting).where(
                    raw_posting.c.run_id == run_id, raw_posting.c.source == source
                )
            )
            removed += result.rowcount
            conn.execute(
                update(run_source)
                .where(run_source.c.run_id == run_id, run_source.c.source == source)
                .values(
                    status=PENDING,
                    pages=0,
                    postings=0,
                    complete=True,
                    started_at=None,
                    finished_at=None,
                    error_type=None,
                    error_message=None,
                )
            )
    return removed
