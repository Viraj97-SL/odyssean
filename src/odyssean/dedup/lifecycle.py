"""Job lifecycle: `closed_at` only on complete fetches (FR-31, NFR-3).

A job is closed when a complete fetch of its source no longer lists it. A failed, capped or
otherwise partial fetch closes nothing. Because a wrong board slug or a vendor glitch can look
like a complete fetch, a sudden loss of more than half of a source's open jobs is held back:
those jobs close only when the previous run also missed them (a confirmed second sighting,
SPEC-001 section 9). A closed job that is seen again is reopened.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import Connection, insert, select, update

from odyssean.pipeline.stage import StageContext
from odyssean.storage.tables import job as job_table
from odyssean.storage.tables import job_observation, raw_posting

MAX_UNCONFIRMED_DROP: Final = 0.5  # a larger drop needs a second sighting


@dataclass(frozen=True)
class LifecycleCounts:
    closed: int = 0
    held_back: int = 0
    reopened: int = 0


def previous_run_ids(conn: Connection, source: str, current_run_id: str) -> set[str] | None:
    """Source job ids the latest earlier run saw for `source`; None if there was no such run."""
    latest = conn.execute(
        select(raw_posting.c.run_id)
        .where(raw_posting.c.source == source, raw_posting.c.run_id != current_run_id)
        .order_by(raw_posting.c.fetched_at.desc(), raw_posting.c.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if latest is None:
        return None
    rows = conn.execute(
        select(raw_posting.c.source_job_id).where(
            raw_posting.c.source == source, raw_posting.c.run_id == latest
        )
    )
    return {r[0] for r in rows}


def seen_source_job_ids(conn: Connection, run_id: str, source: str) -> set[str]:
    """Source job ids stored for `source` in this run (read from the database, not from memory)."""
    rows = conn.execute(
        select(raw_posting.c.source_job_id).where(
            raw_posting.c.run_id == run_id, raw_posting.c.source == source
        )
    )
    return {r[0] for r in rows}


def _reopen(conn: Connection, source: str, seen_ids: Collection[str]) -> int:
    if not seen_ids:
        return 0
    result = conn.execute(
        update(job_table)
        .where(
            job_table.c.source == source,
            job_table.c.source_job_id.in_(list(seen_ids)),
            job_table.c.closed_at.is_not(None),
        )
        .values(closed_at=None)
    )
    return result.rowcount


def _record_closures(
    conn: Connection, run_id: str, source: str, source_job_ids: Collection[str], at: datetime
) -> None:
    """One `is_open = false` observation per job this run closes (SPEC-004 FR-8)."""
    rows = conn.execute(
        select(
            job_table.c.job_id,
            job_table.c.salary_min,
            job_table.c.salary_max,
            job_table.c.salary_currency,
            job_table.c.salary_period,
        ).where(job_table.c.source == source, job_table.c.source_job_id.in_(list(source_job_ids)))
    ).all()
    stored = set(
        conn.execute(
            select(job_observation.c.job_id).where(
                job_observation.c.run_id == run_id,
                job_observation.c.job_id.in_([r.job_id for r in rows]),
            )
        ).scalars()
    )
    if stored:  # a resumed run: the earlier attempt saw these jobs open; they close now
        conn.execute(
            update(job_observation)
            .where(job_observation.c.run_id == run_id, job_observation.c.job_id.in_(stored))
            .values(is_open=False, seen_at=at)
        )
    fresh = [
        {
            "run_id": run_id,
            "job_id": r.job_id,
            "source": source,
            "seen_at": at,
            "is_open": False,
            "salary_min": r.salary_min,
            "salary_max": r.salary_max,
            "salary_currency": r.salary_currency,
            "salary_period": r.salary_period,
        }
        for r in rows
        if r.job_id not in stored
    ]
    if fresh:
        conn.execute(insert(job_observation), fresh)


def close_missing(
    conn: Connection,
    source: str,
    *,
    seen_ids: Collection[str],
    previous_ids: Collection[str] | None,
    closed_at: datetime,
    complete: bool,
    run_id: str | None = None,
) -> LifecycleCounts:
    """Close `source`'s open jobs missing from a complete fetch; do nothing otherwise."""
    if not complete:
        return LifecycleCounts()
    reopened = _reopen(conn, source, seen_ids)
    seen = set(seen_ids)
    open_ids = {
        r[0]
        for r in conn.execute(
            select(job_table.c.source_job_id).where(
                job_table.c.source == source, job_table.c.closed_at.is_(None)
            )
        )
    }
    missing = open_ids - seen
    if open_ids and len(missing) / len(open_ids) > MAX_UNCONFIRMED_DROP:
        # confirmed: also absent from the previous run (no previous run: nothing is confirmed)
        previous = set(previous_ids) if previous_ids is not None else None
        to_close = set() if previous is None else missing - previous
    else:
        to_close = missing
    if to_close:
        if run_id is not None:
            _record_closures(conn, run_id, source, to_close, closed_at)
        conn.execute(
            update(job_table)
            .where(job_table.c.source == source, job_table.c.source_job_id.in_(list(to_close)))
            .values(closed_at=closed_at)
        )
    return LifecycleCounts(len(to_close), len(missing) - len(to_close), reopened)


class LifecycleStage:
    """Close jobs that vanished from complete fetches (FR-31)."""

    name = "lifecycle"

    def run(self, conn: Connection, ctx: StageContext) -> dict[str, int]:
        closed = held = reopened = 0
        for source, complete in sorted(ctx.complete.items()):
            if not complete:  # a partial or failed fetch closes nothing (FR-31)
                continue
            counts = close_missing(
                conn,
                source,
                seen_ids=seen_source_job_ids(conn, ctx.run_id, source),
                previous_ids=previous_run_ids(conn, source, ctx.run_id),
                closed_at=ctx.now(),
                complete=True,
                run_id=ctx.run_id,
            )
            closed, held, reopened = (
                closed + counts.closed,
                held + counts.held_back,
                reopened + counts.reopened,
            )
        return {"closed": closed, "held_back": held, "reopened": reopened}
