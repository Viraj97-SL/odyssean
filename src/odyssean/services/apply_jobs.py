"""Look up a stored job and its dedup cluster for assisted apply (A49, A55).

The `job` table is the SPEC-001 clean layer; apply only reads it. The cluster is every job
that shares `dedup_cluster_id`, so the duplicate guard also sees the same posting listed on
another source.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, ProgrammingError

from odyssean.config.settings import Settings
from odyssean.domain.errors import OdysseanError
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job as job_table


class JobNotFoundError(OdysseanError):
    """No such job in the jobs database."""


@dataclass(frozen=True)
class JobSummary:
    job_id: str
    company_name: str
    title: str
    apply_url: str | None
    description_text: str
    dedup_cluster_id: str


def lookup_job(settings: Settings, job_id: str) -> tuple[JobSummary, tuple[str, ...]]:
    """The job and the ids of its dedup cluster (itself included), or `JobNotFoundError`."""
    engine = create_db_engine(settings)
    try:
        with engine.connect() as conn:
            row = conn.execute(select(job_table).where(job_table.c.job_id == job_id)).first()
            if row is None:
                raise JobNotFoundError(f"no such job: {job_id[:64]!r}")
            members = conn.execute(
                select(job_table.c.job_id).where(
                    job_table.c.dedup_cluster_id == row.dedup_cluster_id
                )
            ).scalars()
            cluster = tuple(sorted({str(m) for m in members} | {job_id}))
    except (OperationalError, ProgrammingError) as error:
        raise JobNotFoundError(
            "the jobs database has no postings yet; run `odyssean ingest` first"
        ) from error
    finally:
        engine.dispose()
    summary = JobSummary(
        job_id=row.job_id,
        company_name=row.company_name,
        title=row.title,
        apply_url=row.apply_url or row.source_url,  # Greenhouse: the posting page is the form
        description_text=row.description_text,
        dedup_cluster_id=row.dedup_cluster_id,
    )
    return summary, cluster
