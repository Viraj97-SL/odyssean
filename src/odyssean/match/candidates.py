"""Load the filtered candidate jobs as `Job` models and fingerprint the corpus (FR-21).

Filters give job ids; ranking stages work on `Job`. The corpus snapshot id is a hash of each
candidate's id and description hash, so two runs over the same jobs share an id and a changed
posting changes it.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Connection, select

from odyssean.domain.job import EmploymentType, Job, SalarySource
from odyssean.storage.tables import job, job_enrichment

_ID_CHUNK = 500


def _employment(value: str | None) -> str:
    known = {e.value for e in EmploymentType}
    return value if value in known else EmploymentType.UNKNOWN.value


def _to_job(row: Any) -> Job:
    return Job(
        job_id=row.job_id,
        source=row.source,
        source_job_id=row.source_job_id,
        source_url=row.source_url,
        apply_url=row.apply_url,
        title=row.title,
        company_name=row.company_name,
        company_norm=row.company_norm,
        employer_id=row.employer_id,
        location_raw=row.location_raw,
        city=row.city,
        region=row.region,
        country=row.country,
        work_model=row.work_model,
        employment_type=_employment(row.employment_type),
        description_text=row.description_text,
        truncated=row.truncated,
        description_hash=row.description_hash,
        salary_min=row.salary_min,
        salary_max=row.salary_max,
        salary_currency=row.salary_currency,
        salary_period=row.salary_period,
        salary_annual_gbp_min=row.salary_annual_gbp_min,
        salary_annual_gbp_max=row.salary_annual_gbp_max,
        salary_source=row.salary_source or SalarySource.NONE,
        posted_at=row.posted_at,
        first_seen_at=row.first_seen_at,
        last_seen_at=row.last_seen_at,
        closed_at=row.closed_at,
        role_family=row.role_family,
        seniority=row.seniority,
        skills=row.skills or [],
        employer_is_licensed_sponsor=row.employer_is_licensed_sponsor,
        offers_sponsorship=row.offers_sponsorship,
        citizens_only=row.citizens_only,
        is_agency=row.is_agency,
        dedup_cluster_id=row.dedup_cluster_id,
        is_canonical=row.is_canonical,
        enrichment_version=row.enrichment_version,
        provenance=row.provenance or {},
        pii_stripped=row.pii_stripped,
        schema_version=row.schema_version,
    )


def load_jobs(conn: Connection, job_ids: Sequence[str]) -> list[Job]:
    """The jobs with these ids (and an enrichment row), sorted by `job_id`."""
    columns = [*job.c, *(c for c in job_enrichment.c if c.name != "job_id")]
    ordered = sorted(set(job_ids))
    found: list[Job] = []
    for start in range(0, len(ordered), _ID_CHUNK):
        chunk = ordered[start : start + _ID_CHUNK]
        query = (
            select(*columns)
            .select_from(job.join(job_enrichment, job_enrichment.c.job_id == job.c.job_id))
            .where(job.c.job_id.in_(chunk))
            .order_by(job.c.job_id)
        )
        found.extend(_to_job(row) for row in conn.execute(query))
    return found


def corpus_snapshot_id(jobs: Sequence[Job]) -> str:
    """Hash of the candidates' ids and description hashes, independent of their order."""
    digest = hashlib.sha256()
    for item in sorted(jobs, key=lambda j: j.job_id):
        digest.update(f"{item.job_id}\x1f{item.description_hash}\x1e".encode())
    return digest.hexdigest()[:16]
