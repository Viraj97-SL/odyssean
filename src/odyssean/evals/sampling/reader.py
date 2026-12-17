"""Read-only access to the LOCAL jobs database for sampling (SPEC-005 FR-1, NFR-2, T-57).

Refuses, with `SamplingRefusedError` (exit 3), anything that is not a SQLite file inside `data_dir`:
a PostgreSQL URL, an in-memory database, a file elsewhere, a file that does not exist (so a typo
never creates an empty database). The connection is opened with SQLite's `mode=ro`, so a write
fails even if the code is wrong. The error text never echoes the URL, which may hold a password.
Only sources whose publication policy is `aggregate_ok` (ADR-0002) are eligible; a source with no
known policy fails closed.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path

from sqlalchemy import Engine, create_engine, select
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import ArgumentError

from odyssean.config.settings import Settings
from odyssean.domain.errors import OdysseanError
from odyssean.domain.job import Job
from odyssean.domain.policy import Publication
from odyssean.evals.cache import PostingText
from odyssean.evals.sampling.duplicates import PairRow
from odyssean.evals.sampling.sample import Candidate
from odyssean.match.candidates import load_jobs
from odyssean.storage.engine import resolve_database_url
from odyssean.storage.tables import job, job_enrichment

_ID_CHUNK = 500
REFUSAL = "refused: only an existing local SQLite file inside data_dir may be sampled"


class SamplingRefusedError(OdysseanError):
    """The database may not be sampled; the CLI maps this to exit code 3."""


def _sqlite_path(raw: str) -> Path:
    """The file named by a path or a `sqlite:` URL; anything else is refused."""
    if "://" not in raw:
        return Path(raw)
    try:
        url = make_url(raw)
    except ArgumentError as exc:
        raise SamplingRefusedError(REFUSAL) from exc
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise SamplingRefusedError(REFUSAL)
    return Path(url.database)


def local_sqlite_path(settings: Settings, database: str | None = None) -> Path:
    """Resolve the database to sample, or refuse."""
    raw = database if database is not None else resolve_database_url(settings)
    path = _sqlite_path(raw).resolve()
    if not path.is_relative_to(settings.data_dir.resolve()) or not path.is_file():
        raise SamplingRefusedError(REFUSAL)
    return path


def open_local_readonly(settings: Settings, database: str | None = None) -> Engine:
    """A read-only engine on the local jobs database (see the module docstring)."""
    uri = f"file:{local_sqlite_path(settings, database).as_posix()}?mode=ro"
    return create_engine("sqlite://", creator=lambda: sqlite3.connect(uri, uri=True))


def _eligible(policies: Mapping[str, Publication]) -> list[str]:
    return [s for s, policy in policies.items() if policy is Publication.AGGREGATE_OK]


def read_pair_rows(engine: Engine, policies: Mapping[str, Publication]) -> list[PairRow]:
    """Every job (canonical or merged) of `aggregate_ok` sources, for duplicate-pair drawing."""
    query = (
        select(
            job.c.job_id,
            job.c.dedup_cluster_id,
            job.c.source,
            job.c.company_norm,
            job.c.description_text,
            job.c.description_hash,
        )
        .where(job.c.source.in_(_eligible(policies)))
        .order_by(job.c.job_id)
    )
    with engine.connect() as conn:
        return [PairRow(*row) for row in conn.execute(query)]


def read_candidates(engine: Engine, policies: Mapping[str, Publication]) -> list[Candidate]:
    """Canonical, enriched jobs of `aggregate_ok` sources, as sampler candidates."""
    query = (
        select(
            job.c.job_id,
            job.c.source,
            job_enrichment.c.role_family,
            job_enrichment.c.seniority,
            job.c.description_hash,
        )
        .join(job_enrichment, job_enrichment.c.job_id == job.c.job_id)
        .where(job.c.is_canonical.is_(True), job.c.source.in_(_eligible(policies)))
        .order_by(job.c.job_id)
    )
    with engine.connect() as conn:
        return [Candidate(*row) for row in conn.execute(query)]


def read_open_jobs(engine: Engine, policies: Mapping[str, Publication]) -> list[Job]:
    """Open, canonical, enriched jobs of `aggregate_ok` sources as `Job` models."""
    query = (
        select(job.c.job_id)
        .join(job_enrichment, job_enrichment.c.job_id == job.c.job_id)
        .where(
            job.c.is_canonical.is_(True),
            job.c.closed_at.is_(None),
            job.c.source.in_(_eligible(policies)),
        )
    )
    with engine.connect() as conn:
        ids = [str(row[0]) for row in conn.execute(query)]
        return load_jobs(conn, ids)


def read_texts(engine: Engine, job_ids: Sequence[str]) -> list[PostingText]:
    """The stored (already PII-stripped) text of these jobs, for the local text cache."""
    wanted = sorted(set(job_ids))
    found: list[PostingText] = []
    with engine.connect() as conn:
        for start in range(0, len(wanted), _ID_CHUNK):
            query = select(
                job.c.job_id, job.c.description_text, job.c.description_hash, job.c.truncated
            ).where(job.c.job_id.in_(wanted[start : start + _ID_CHUNK]))
            found += [PostingText(*row) for row in conn.execute(query)]
    return found
