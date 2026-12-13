"""The enrichment stage: fills the curated layer from the clean layer (FR-27, FR-28).

The skills also go to the normalised `skill`/`job_skill` tables and the `company` dimension is
kept in step (SPEC-004). A job is enriched when it has no `job_enrichment` row or its row carries
another `enrichment_version`. Rows are read in `job_id` order and written in chunks, so memory
stays flat and a rebuild from an empty curated layer is identical run to run (AC-28).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Final

from sqlalchemy import Connection, delete, insert, select

from odyssean.config.settings import SalarySettings
from odyssean.enrich.company_sync import sync_companies
from odyssean.enrich.job import ENRICHMENT_VERSION, EnrichContext, EnrichInput, enrich_job
from odyssean.enrich.skill_store import write_job_skills
from odyssean.enrich.sponsorship import load_sponsor_index
from odyssean.pipeline.stage import StageContext
from odyssean.storage.tables import job, job_enrichment, raw_posting

CHUNK: Final = 1_000
_WORKPLACE = raw_posting.c.payload["workplace_type_raw"].as_string()


def _pending(conn: Connection) -> Iterator[EnrichInput]:
    """Jobs that need enriching; the structured workplace type comes from the raw layer if kept."""
    query = (
        select(
            job.c.job_id,
            job.c.source,
            job.c.title,
            job.c.company_norm,
            job.c.description_text,
            job.c.location_raw,
            job.c.salary_min,
            job.c.salary_max,
            job.c.salary_currency,
            job.c.salary_period,
            _WORKPLACE.label("workplace_type_raw"),
        )
        .select_from(
            job.outerjoin(raw_posting, job.c.raw_posting_id == raw_posting.c.id).outerjoin(
                job_enrichment, job_enrichment.c.job_id == job.c.job_id
            )
        )
        .where(
            job_enrichment.c.enrichment_version.is_(None)
            | (job_enrichment.c.enrichment_version != ENRICHMENT_VERSION)
        )
        .order_by(job.c.job_id)
    )
    for row in conn.execute(query).mappings():
        yield EnrichInput(**row)


def _write(conn: Connection, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    conn.execute(
        delete(job_enrichment).where(job_enrichment.c.job_id.in_([r["job_id"] for r in rows]))
    )
    conn.execute(insert(job_enrichment), rows)
    write_job_skills(conn, rows)


def enrich_pending(
    conn: Connection, salary: SalarySettings, uk_sources: frozenset[str] = frozenset()
) -> int:
    """Enrich every pending job inside the caller's transaction; returns how many."""
    ctx = EnrichContext(salary, load_sponsor_index(conn), uk_sources)
    pending = list(_pending(conn))  # materialised: the writes below must not disturb the cursor
    for start in range(0, len(pending), CHUNK):
        _write(conn, [enrich_job(item, ctx) for item in pending[start : start + CHUNK]])
    sync_companies(conn)
    return len(pending)


class EnrichStage:
    """Pipeline stage wrapper around `enrich_pending`."""

    name = "enrich"

    def __init__(self, salary: SalarySettings, uk_sources: frozenset[str] = frozenset()) -> None:
        self._salary = salary
        self._uk_sources = uk_sources

    def run(self, conn: Connection, ctx: StageContext) -> dict[str, int]:
        return {"enriched": enrich_pending(conn, self._salary, self._uk_sources)}
