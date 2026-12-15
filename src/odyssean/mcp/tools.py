"""Tool bodies of the read-only MCP server (FR-47).

Plain functions over a SQLAlchemy `Connection`, so they are testable without the MCP SDK. They
read only the tables in `READ_TABLES`, never the CV store, and never fetch a URL. All values come
from bound parameters; no argument is ever interpolated into SQL. Posting text is untrusted: it
leaves here only as a short, PII-stripped excerpt (FR-48).
"""

from __future__ import annotations

import re
from typing import Any, Final

from sqlalchemy import ColumnElement, Connection, Row, and_, func, or_, select

from odyssean.mcp import schemas
from odyssean.pii.strip import strip_pii
from odyssean.snapshot.suppression import DEFAULT_MIN_CELL
from odyssean.storage.tables import (
    job,
    job_enrichment,
    snapshot,
    snapshot_metric,
)
from odyssean.storage.tables import source_status as source_status_table

READ_TABLES: Final = frozenset(
    t.name for t in (job, job_enrichment, snapshot, snapshot_metric, source_status_table)
)
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f]+")
_ELLIPSIS: Final = "..."
_LIKE_ESCAPE: Final = "\\"


def _clip(value: str, limit: int) -> str:
    """Collapse whitespace and control characters, then cut to `limit` characters."""
    flat = " ".join(_CONTROL.sub(" ", value).split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - len(_ELLIPSIS)].rstrip() + _ELLIPSIS


def _clean(value: str, limit: int) -> str:
    return _clip(strip_pii(value).text, limit)


def _like(term: str) -> str:
    escaped = term.lower()
    for char in (_LIKE_ESCAPE, "%", "_"):
        escaped = escaped.replace(char, _LIKE_ESCAPE + char)
    return f"%{escaped}%"


def _filters(args: schemas.SearchJobsArgs) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [
        job.c.is_canonical.is_(True),
        job.c.closed_at.is_(None),
    ]
    if args.role_family is not None:
        conditions.append(job_enrichment.c.role_family == args.role_family.value)
    if args.seniority is not None:
        conditions.append(job_enrichment.c.seniority == args.seniority.value)
    if args.remote is True:
        conditions.append(job_enrichment.c.work_model == "remote")
    elif args.remote is False:
        conditions.append(job_enrichment.c.work_model != "remote")
    if args.location:
        pattern = _like(args.location)
        conditions.append(
            or_(
                *(
                    func.lower(column).like(pattern, escape=_LIKE_ESCAPE)
                    for column in (job.c.city, job.c.region, job.c.location_raw)
                )
            )
        )
    if args.query:
        pattern = _like(args.query)
        conditions.append(
            or_(
                *(
                    func.lower(column).like(pattern, escape=_LIKE_ESCAPE)
                    for column in (job.c.title, job.c.company_name, job.c.description_text)
                )
            )
        )
    return conditions


def search_jobs(conn: Connection, args: schemas.SearchJobsArgs) -> schemas.SearchJobsResult:
    """Open canonical jobs matching the filters: ids, titles, companies and short excerpts."""
    statement = (
        select(
            job.c.job_id,
            job.c.title,
            job.c.company_name,
            job.c.city,
            job.c.description_text,
            job_enrichment.c.role_family,
            job_enrichment.c.seniority,
            job_enrichment.c.work_model,
        )
        .select_from(job.outerjoin(job_enrichment, job_enrichment.c.job_id == job.c.job_id))
        .where(and_(*_filters(args)))
        .order_by(job.c.last_seen_at.desc(), job.c.job_id)
        .limit(args.limit)
    )
    jobs = [
        schemas.JobExcerpt(
            job_id=row.job_id,
            title=_clean(row.title, schemas.MAX_TITLE_CHARS),
            company=_clean(row.company_name, schemas.MAX_COMPANY_CHARS),
            location=row.city,
            role_family=row.role_family,
            seniority=row.seniority,
            work_model=row.work_model,
            excerpt=_clean(row.description_text, schemas.MAX_EXCERPT_CHARS),
        )
        for row in conn.execute(statement)
    ]
    return schemas.SearchJobsResult(jobs=jobs, count=len(jobs))


def _selected_snapshot(conn: Connection, week: str | None) -> tuple[int, str] | None:
    statement = select(snapshot.c.snapshot_id, snapshot.c.week).order_by(
        snapshot.c.built_at.desc(), snapshot.c.snapshot_id.desc()
    )
    if week is not None:
        statement = statement.where(snapshot.c.week == week)
    row = conn.execute(statement.limit(1)).first()
    return None if row is None else (int(row.snapshot_id), str(row.week))


def _cell(row: Row[Any]) -> schemas.StatCell:
    """A snapshot cell; anything suppressed or under the minimum size loses value and count."""
    hidden = bool(row.suppressed) or (row.n is not None and row.n < DEFAULT_MIN_CELL)
    return schemas.StatCell(
        metric=row.metric,
        dimension=row.dimension,
        key=None if row.key is None else _clip(row.key, schemas.MAX_TITLE_CHARS),
        dimension2=row.dimension2,
        key2=None if row.key2 is None else _clip(row.key2, schemas.MAX_TITLE_CHARS),
        value=schemas.SUPPRESSED_VALUE if hidden else row.value,
        n=None if hidden else row.n,
    )


def market_stats(conn: Connection, args: schemas.MarketStatsArgs) -> schemas.MarketStatsResult:
    """Cells of the latest (or named) snapshot; suppressed cells carry no value or count."""
    chosen = _selected_snapshot(conn, args.week)
    if chosen is None:
        return schemas.MarketStatsResult(week=None, cells=[], min_cell_size=DEFAULT_MIN_CELL)
    snapshot_id, week = chosen
    statement = select(snapshot_metric).where(snapshot_metric.c.snapshot_id == snapshot_id)
    if args.metric is not None:
        statement = statement.where(snapshot_metric.c.metric == args.metric)
    if args.dimension is not None:
        statement = statement.where(snapshot_metric.c.dimension == args.dimension)
    statement = statement.order_by(snapshot_metric.c.id).limit(args.limit)
    cells = [_cell(row) for row in conn.execute(statement)]
    return schemas.MarketStatsResult(week=week, cells=cells, min_cell_size=DEFAULT_MIN_CELL)


def source_status(conn: Connection) -> schemas.SourceStatusResult:
    """The latest status per source; error messages are left out (they can echo remote text)."""
    statement = (
        select(
            source_status_table.c.source_id,
            source_status_table.c.status,
            source_status_table.c.last_attempt_at,
            source_status_table.c.last_success_at,
            source_status_table.c.consecutive_failures,
        )
        .order_by(source_status_table.c.source_id)
        .limit(schemas.MAX_SOURCES)
    )
    sources = [
        schemas.SourceInfo(
            source_id=row.source_id,
            status=row.status,
            last_attempt_at=row.last_attempt_at.isoformat(),
            last_success_at=None
            if row.last_success_at is None
            else row.last_success_at.isoformat(),
            consecutive_failures=row.consecutive_failures,
        )
        for row in conn.execute(statement)
    ]
    return schemas.SourceStatusResult(sources=sources)
