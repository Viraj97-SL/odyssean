"""Read side of the run timeline: `runs list` and `runs show` (SPEC-004 FR-15).

Everything is read from `run`, `run_source` and `run_event`, so it also works while a run is
still going (another terminal, another process). Rendering is plain fixed-width text.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from sqlalchemy import Engine, func, select

from odyssean.storage.run_sources import SourceRow, load_sources
from odyssean.storage.tables import run, run_event, run_source

DEFAULT_LIST_LIMIT: Final = 20
STAMP: Final = "%Y-%m-%d %H:%M:%S"
CLOCK: Final = "%H:%M:%S"


@dataclass(frozen=True)
class RunSummary:
    run_id: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    sources: int
    postings: int

    @property
    def duration_seconds(self) -> float | None:
        if self.finished_at is None:
            return None
        return (self.finished_at - self.started_at).total_seconds()


@dataclass(frozen=True)
class EventRow:
    at: datetime
    kind: str
    source: str | None
    stage: str | None
    status: str | None
    message: str | None
    data: dict[str, object] | None


@dataclass(frozen=True)
class RunDetail:
    summary: RunSummary
    sources: list[SourceRow]
    events: list[EventRow]


def list_runs(engine: Engine, limit: int = DEFAULT_LIST_LIMIT) -> list[RunSummary]:
    """The most recent runs, newest first, with their source and posting totals."""
    totals = (
        select(
            run_source.c.run_id.label("run_id"),
            func.count().label("sources"),
            func.coalesce(func.sum(run_source.c.postings), 0).label("postings"),
        )
        .group_by(run_source.c.run_id)
        .subquery()
    )
    query = (
        select(
            run.c.run_id,
            run.c.status,
            run.c.started_at,
            run.c.finished_at,
            func.coalesce(totals.c.sources, 0).label("sources"),
            func.coalesce(totals.c.postings, 0).label("postings"),
        )
        .select_from(run.outerjoin(totals, totals.c.run_id == run.c.run_id))
        .order_by(run.c.started_at.desc(), run.c.run_id)
        .limit(limit)
    )
    with engine.connect() as conn:
        return [RunSummary(**row) for row in conn.execute(query).mappings()]


def load_run(engine: Engine, run_id: str) -> RunDetail | None:
    """One run with its per-source rows and event timeline; None for an unknown id."""
    summaries = [s for s in list_runs(engine, limit=1_000_000) if s.run_id == run_id]
    if not summaries:
        return None
    with engine.connect() as conn:
        rows = conn.execute(
            select(run_event).where(run_event.c.run_id == run_id).order_by(run_event.c.id)
        ).mappings()
        events = [
            EventRow(
                r["at"], r["kind"], r["source"], r["stage"], r["status"], r["message"], r["data"]
            )
            for r in rows
        ]
    return RunDetail(summaries[0], load_sources(engine, run_id), events)


def _stamp(value: datetime | None) -> str:
    return value.strftime(STAMP) if value else "-"


def render_list(runs: list[RunSummary]) -> str:
    header = (
        f"{'run id':<34} {'status':<10} {'started (UTC)':<20} {'seconds':>8} "
        f"{'src':>4} {'postings':>9}"
    )
    lines = [header]
    for r in runs:
        seconds = "-" if r.duration_seconds is None else f"{r.duration_seconds:.1f}"
        lines.append(
            f"{r.run_id:<34} {r.status:<10} {_stamp(r.started_at):<20} {seconds:>8} "
            f"{r.sources:>4} {r.postings:>9}"
        )
    return "\n".join(lines)


def _source_line(row: SourceRow) -> str:
    error = f"  {row.error_type}" if row.error_type else ""
    partial = "" if row.complete else " partial"
    return (
        f"  {row.source:<18} {row.status:<9} {row.pages:>6} {row.postings:>9} "
        f"{row.duration_seconds:>8.1f}{partial}{error}"
    )


def _event_line(event: EventRow) -> str:
    what = event.source or event.stage or ""
    status = f" {event.status}" if event.status else ""
    extra = f" ({event.message})" if event.message else ""
    counts = " " + ", ".join(f"{k}={v}" for k, v in event.data.items()) if event.data else ""
    return f"  {event.at.strftime(CLOCK)}  {event.kind:<16} {what}{status}{extra}{counts}".rstrip()


def render_run(detail: RunDetail) -> str:
    s = detail.summary
    seconds = "running" if s.duration_seconds is None else f"{s.duration_seconds:.1f}s"
    lines = [
        f"Run {s.run_id}: {s.status}",
        f"Started {_stamp(s.started_at)} UTC, finished {_stamp(s.finished_at)} ({seconds})",
        "Sources:",
        f"  {'source':<18} {'status':<9} {'pages':>6} {'postings':>9} {'seconds':>8}",
    ]
    lines.extend(_source_line(row) for row in detail.sources)
    lines.append("Timeline:")
    lines.extend(_event_line(e) for e in detail.events)
    return "\n".join(lines)
