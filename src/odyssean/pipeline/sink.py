"""Write fetched postings to the raw layer as they arrive (SPEC-004 FR-1, ADR-0009).

`PostingSink` strips PII from a batch, inserts it into `raw_posting` and updates the source's
`run_source` counters in one short transaction. `PostingBuffer` sits between a connector and the
sink: it holds at most one batch (never across a page boundary), flushes it, and logs progress.
Without a sink the buffer simply keeps the postings, which is what a dry run needs.
"""

from __future__ import annotations

import logging
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Final

from sqlalchemy import Engine, insert
from sqlalchemy.exc import DisconnectionError, OperationalError, SQLAlchemyError

from odyssean.domain.raw import RawPosting
from odyssean.pii.posting import strip_raw_posting
from odyssean.storage.run_sources import record_progress
from odyssean.storage.tables import raw_posting

logger = logging.getLogger("odyssean.pipeline")

DEFAULT_BATCH_SIZE: Final = 100


class PersistenceError(RuntimeError):
    """The database refused a batch. Not a source fault: it must stop the run, not be recorded
    as the source failing."""


class PostingSink:
    """Persists batches for one run. PII is stripped here, before the first write (FR-15)."""

    def __init__(
        self,
        engine: Engine,
        run_id: str,
        *,
        retention_days: int,
        guard: Callable[[], None] | None = None,
    ) -> None:
        self._engine = engine
        self._guard = guard  # raises when this run may no longer write (its lock was taken over)
        self._run_id = run_id
        self._retention = timedelta(days=retention_days)
        self.pii_removed: Counter[str] = Counter()

    def write_batch(
        self, source: str, postings: Sequence[RawPosting], *, pages: int, total: int
    ) -> None:
        if self._guard is not None:
            self._guard()
        rows = [self._row(p) for p in postings]
        try:
            try:
                self._write(source, rows, pages, total)
            except (OperationalError, DisconnectionError) as exc:
                # A dropped connection: the pool has discarded it, so one retry gets a fresh one.
                logger.warning(
                    "retrying a batch after a database connection error",
                    extra={"source": source, "error_type": type(exc).__name__},
                )
                self._write(source, rows, pages, total)
        except SQLAlchemyError as exc:
            raise PersistenceError(
                f"could not store a batch for {source}: {type(exc).__name__}"
            ) from exc

    def _write(self, source: str, rows: list[dict[str, Any]], pages: int, total: int) -> None:
        with self._engine.begin() as conn:
            if rows:
                conn.execute(insert(raw_posting), rows)
            record_progress(conn, self._run_id, source, pages=pages, postings=total)

    def _row(self, posting: RawPosting) -> dict[str, Any]:
        stripped = strip_raw_posting(posting)
        self.pii_removed.update(stripped.counts)
        clean = stripped.posting
        return {
            "run_id": self._run_id,
            "source": clean.source,
            "source_job_id": clean.source_job_id,
            "fetched_at": clean.fetched_at,
            "retain_until": clean.fetched_at + self._retention,
            "payload": clean.model_dump(mode="json"),
        }


@dataclass
class PostingBuffer:
    """Collects a connector's postings and flushes them to the sink in small batches."""

    source: str
    sink: PostingSink | None = None
    batch_size: int = DEFAULT_BATCH_SIZE
    clock: Callable[[], float] = time.monotonic
    kept: list[RawPosting] = field(default_factory=list)  # only used when there is no sink
    total: int = 0
    max_buffered: int = 0  # high-water mark of postings held at once
    _pending: list[RawPosting] = field(default_factory=list)
    _page: int = 0
    _written: int = 0
    _started: float = field(default=0.0)

    def __post_init__(self) -> None:
        self._started = self.clock()

    def add(self, posting: RawPosting, pages: int) -> None:
        """Take one posting; `pages` is the connector's page count when it was yielded."""
        self.total += 1
        if self.sink is None:
            self.kept.append(posting)
            return
        if self._pending and pages != self._page:  # a new page began: close the previous batch
            self.flush(self._page)
        self._page = pages
        self._pending.append(posting)
        self.max_buffered = max(self.max_buffered, len(self._pending))
        if len(self._pending) >= self.batch_size:
            self.flush(pages)

    def flush(self, pages: int) -> None:
        """Write what is buffered (a no-op when empty) and log progress."""
        if self.sink is None or not self._pending:
            return
        batch, self._pending = self._pending, []
        written = self._written + len(batch)
        self.sink.write_batch(self.source, batch, pages=pages, total=written)
        self._written = written
        logger.info(
            "source progress",
            extra={
                "source": self.source,
                "page": pages,
                "batch": len(batch),
                "postings": written,
                "elapsed_seconds": round(self.clock() - self._started, 1),
            },
        )
