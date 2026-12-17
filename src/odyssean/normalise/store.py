"""Write normaliser output to the raw, reject and clean tables (FR-2, FR-15, FR-28).

Only PII-stripped data reaches this module: `normalise_postings` strips before it normalises, and
what is written is the stripped posting. A posting that fails validation never touches the `job`
table; it gets one reject row per reason. A job whose `(source, source_job_id)` is already in the
clean layer is counted as `existing`; its `last_seen_at` moves forward (FR-17).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy import Connection, delete, insert, select

from odyssean.dedup.exact import record_sighting
from odyssean.domain.job import Job
from odyssean.domain.raw import RawPosting
from odyssean.normalise.pipeline import NormalisedPosting, normalise_posting
from odyssean.storage.tables import job as job_table
from odyssean.storage.tables import job_observation, raw_posting, reject

_JOB_COLUMNS = frozenset(column.name for column in job_table.columns)
RUN_CHUNK = 1_000


@dataclass
class NormaliseCounts:
    """Per-stage counts for the run report (FR-33)."""

    received: int = 0
    normalised: int = 0
    existing: int = 0
    rejected_postings: int = 0
    reject_reasons: Counter[str] = field(default_factory=Counter)
    pii_removed: Counter[str] = field(default_factory=Counter)


def _raw_values(posting: RawPosting, run_id: str, retention_days: int) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "source": posting.source,
        "source_job_id": posting.source_job_id,
        "fetched_at": posting.fetched_at,
        "retain_until": posting.fetched_at + timedelta(days=retention_days),
        "payload": posting.model_dump(mode="json"),
    }


def _job_values(job: Job, raw_id: int) -> dict[str, Any]:
    values = job.model_dump(mode="python")
    row = {name: value for name, value in values.items() if name in _JOB_COLUMNS}
    row["source_url"] = str(job.source_url)
    row["apply_url"] = str(job.apply_url) if job.apply_url else None
    row["employment_type"] = job.employment_type.value
    row["salary_period"] = job.salary_period.value if job.salary_period else None
    row["raw_posting_id"] = raw_id
    return row


def _insert_raw(conn: Connection, posting: RawPosting, run_id: str, retention_days: int) -> int:
    key = conn.execute(
        insert(raw_posting).values(**_raw_values(posting, run_id, retention_days))
    ).inserted_primary_key
    if key is None:
        raise RuntimeError("raw_posting insert returned no primary key")
    return int(key[0])


def _is_known(conn: Connection, source: str, source_job_id: str) -> bool:
    found = conn.execute(
        select(job_table.c.job_id).where(
            job_table.c.source == source, job_table.c.source_job_id == source_job_id
        )
    ).first()
    return found is not None


def _write_rejects(
    conn: Connection, result: NormalisedPosting, run_id: str, counts: NormaliseCounts
) -> None:
    posting = result.posting
    for reason in result.reasons:
        conn.execute(
            insert(reject).values(
                run_id=run_id,
                source=posting.source,
                source_job_id=posting.source_job_id,
                reason=reason,
                rejected_at=posting.fetched_at,
                payload=posting.model_dump(mode="json"),
            )
        )
        counts.reject_reasons[reason.split(":")[0]] += 1
    counts.rejected_postings += 1


def _apply_result(
    conn: Connection,
    result: NormalisedPosting,
    raw_id: int,
    run_id: str,
    counts: NormaliseCounts,
) -> None:
    """Route one normalised posting: a reject, a sighting of a known job, or a new job."""
    posting = result.posting
    if result.job is None:
        _write_rejects(conn, result, run_id, counts)
    elif _is_known(conn, posting.source, posting.source_job_id):
        record_sighting(conn, posting.source, posting.source_job_id, posting.fetched_at)
        counts.existing += 1
    else:
        conn.execute(insert(job_table).values(**_job_values(result.job, raw_id)))
        counts.normalised += 1


def store_normalised(
    conn: Connection,
    run_id: str,
    results: Iterable[NormalisedPosting],
    *,
    raw_retention_days: int,
) -> NormaliseCounts:
    """Persist stripped raw rows, rejects and new clean jobs inside the caller's transaction."""
    counts = NormaliseCounts()
    for result in results:
        counts.received += 1
        counts.pii_removed.update(result.strip_counts)
        posting = result.posting
        raw_id = _insert_raw(conn, posting, run_id, raw_retention_days)
        _apply_result(conn, result, raw_id, run_id, counts)
    return counts


def _observation(job: Job, run_id: str) -> dict[str, Any]:
    """The job as this run saw it: open, with the salary as posted now (SPEC-004 FR-8)."""
    return {
        "run_id": run_id,
        "job_id": job.job_id,
        "source": job.source,
        "seen_at": job.last_seen_at,
        "is_open": True,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "salary_currency": job.salary_currency,
        "salary_period": job.salary_period.value if job.salary_period else None,
    }


def _record_observations(
    conn: Connection, run_id: str, observed: dict[str, dict[str, Any]]
) -> None:
    """Insert the observations not already stored for this run (a resumed run repeats stages)."""
    if not observed:
        return
    stored = set(
        conn.execute(
            select(job_observation.c.job_id).where(
                job_observation.c.run_id == run_id, job_observation.c.job_id.in_(list(observed))
            )
        ).scalars()
    )
    fresh = [row for job_id, row in observed.items() if job_id not in stored]
    if fresh:
        conn.execute(insert(job_observation), fresh)


def normalise_run(
    conn: Connection, run_id: str, *, description_max_chars: int, chunk_size: int = RUN_CHUNK
) -> NormaliseCounts:
    """Normalise the run's stored raw rows into the clean layer, in id order and bounded chunks.

    The rows were stripped of personal data when they were written. The stage is idempotent:
    this run's earlier rejects are cleared first, and a job that already exists is only counted
    as seen again, so a resumed run can call it twice (SPEC-004 FR-4).
    """
    conn.execute(delete(reject).where(reject.c.run_id == run_id))
    counts = NormaliseCounts()
    last_id = 0
    while True:
        rows = conn.execute(
            select(raw_posting.c.id, raw_posting.c.payload)
            .where(raw_posting.c.run_id == run_id, raw_posting.c.id > last_id)
            .order_by(raw_posting.c.id)
            .limit(chunk_size)
        ).all()
        if not rows:
            return counts
        observed: dict[str, dict[str, Any]] = {}
        for raw_id, payload in rows:
            counts.received += 1
            result = normalise_posting(
                RawPosting.model_validate(payload), description_max_chars=description_max_chars
            )
            counts.pii_removed.update(result.strip_counts)
            _apply_result(conn, result, int(raw_id), run_id, counts)
            if result.job is not None:
                observed.setdefault(result.job.job_id, _observation(result.job, run_id))
        _record_observations(conn, run_id, observed)
        last_id = int(rows[-1][0])


def normalise_postings(
    conn: Connection,
    run_id: str,
    postings: Iterable[RawPosting],
    *,
    description_max_chars: int,
    raw_retention_days: int,
) -> NormaliseCounts:
    """Strip, normalise and store each posting; PII never reaches a write (FR-15)."""
    results = (normalise_posting(p, description_max_chars=description_max_chars) for p in postings)
    return store_normalised(conn, run_id, results, raw_retention_days=raw_retention_days)


def rebuild_clean_from_raw(conn: Connection, *, description_max_chars: int) -> NormaliseCounts:
    """Re-normalise every retained raw posting into an empty clean layer, offline (FR-30).

    Raw rows are read oldest first, so `first_seen_at` is the earliest fetch and repeat sightings
    move `last_seen_at` forward, as in a live run. Rejects are not rewritten (they are raw-layer).
    Postings whose raw rows were deleted by retention are gone from the rebuilt layer.
    """
    counts = NormaliseCounts()
    rows = conn.execute(
        select(raw_posting.c.id, raw_posting.c.payload).order_by(
            raw_posting.c.fetched_at, raw_posting.c.id
        )
    ).all()
    for raw_id, payload in rows:
        counts.received += 1
        result = normalise_posting(
            RawPosting.model_validate(payload), description_max_chars=description_max_chars
        )
        posting = result.posting
        if result.job is None:
            counts.rejected_postings += 1
        elif _is_known(conn, posting.source, posting.source_job_id):
            record_sighting(conn, posting.source, posting.source_job_id, posting.fetched_at)
            counts.existing += 1
        else:
            conn.execute(insert(job_table).values(**_job_values(result.job, int(raw_id))))
            counts.normalised += 1
    return counts
