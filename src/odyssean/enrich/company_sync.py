"""Keep the `company` dimension in step with the clean layer and link employers (SPEC-004 FR-10).

One `company` row per `job.company_norm`. A company whose normalised name equals a registered
employer's normalised name is linked to that employer, and `job.employer_id` is filled for its
jobs. The company table is not rebuilt with the clean layer, so it survives `process --from raw`.
"""

from __future__ import annotations

from sqlalchemy import Connection, func, insert, select, update

from odyssean.normalise.company import normalise_company
from odyssean.storage.tables import company, job
from odyssean.storage.tables import employer as employer_table


def _employer_index(conn: Connection) -> dict[str, str]:
    """Normalised employer name to employer id; the lowest id wins a tie."""
    index: dict[str, str] = {}
    rows = conn.execute(
        select(employer_table.c.employer_id, employer_table.c.name).order_by(
            employer_table.c.employer_id
        )
    )
    for employer_id, name in rows:
        try:
            index.setdefault(normalise_company(name), employer_id)
        except ValueError:  # a blank name cannot be matched
            continue
    return index


def sync_companies(conn: Connection) -> int:
    """Insert or refresh a `company` row per company and link employers; returns rows touched."""
    stored = {
        r.company_norm: r
        for r in conn.execute(
            select(company.c.company_norm, company.c.first_seen_at, company.c.last_seen_at)
        )
    }
    seen = conn.execute(
        select(
            job.c.company_norm,
            func.min(job.c.company_name).label("display_name"),
            func.min(job.c.first_seen_at).label("first_seen_at"),
            func.max(job.c.last_seen_at).label("last_seen_at"),
        ).group_by(job.c.company_norm)
    )
    inserts = []
    touched = 0
    for row in seen:
        old = stored.get(row.company_norm)
        if old is None:
            inserts.append(row._asdict() | {"employer_id": None})
        elif (old.first_seen_at, old.last_seen_at) != (row.first_seen_at, row.last_seen_at):
            conn.execute(
                update(company)
                .where(company.c.company_norm == row.company_norm)
                .values(first_seen_at=row.first_seen_at, last_seen_at=row.last_seen_at)
            )
            touched += 1
    if inserts:
        conn.execute(insert(company), inserts)
    _link_employers(conn)
    return touched + len(inserts)


def _link_employers(conn: Connection) -> None:
    for norm, employer_id in _employer_index(conn).items():
        conn.execute(
            update(company)
            .where(company.c.company_norm == norm, company.c.employer_id.is_(None))
            .values(employer_id=employer_id)
        )
        conn.execute(
            update(job)
            .where(job.c.company_norm == norm, job.c.employer_id.is_(None))
            .values(employer_id=employer_id)
        )
