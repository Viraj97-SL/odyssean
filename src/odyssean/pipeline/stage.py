"""Stage protocol and per-source fetch (NFR-3, T-25).

A `Stage` does one step of the pipeline inside one database transaction supplied by the runner:
it either commits all its writes or none. `fetch_source` fetches one connector's postings and
turns every outcome, including failure, into a `SourceResult`; it never lets a connector's error
escape, so one failing source cannot stop the others.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol

from sqlalchemy import Connection

from odyssean.connectors.base import Connector, FetchContext, FetchStats
from odyssean.connectors.http.client import HttpClient, SourceClient
from odyssean.domain.employer import Employer
from odyssean.domain.errors import ConnectorError, PolicyViolation, SourceDeadlineExceeded
from odyssean.domain.raw import RawPosting
from odyssean.normalise.store import normalise_run
from odyssean.pipeline.sink import (
    DEFAULT_BATCH_SIZE,
    PersistenceError,
    PostingBuffer,
    PostingSink,
)

logger = logging.getLogger("odyssean.pipeline")

UNEXPECTED_ERROR_REASON: Final = "unexpected error ({error_type}); see the logs"


class SourceStatus(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"  # fetched something but incomplete, or failed part way
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class SourceResult:
    """What happened to one source in one run (FR-33)."""

    source_id: str
    status: SourceStatus
    reason: str | None = None
    error_type: str | None = None
    postings: int = 0
    pages: int = 0
    complete: bool = True
    duration_seconds: float = 0.0


@dataclass(frozen=True)
class StageResult:
    """The outcome of one stage; `counts` feeds the run report."""

    name: str
    status: str  # "ok" or "failed"
    counts: Mapping[str, int]
    duration_seconds: float = 0.0
    error_type: str | None = None


@dataclass(frozen=True)
class StageContext:
    """What a stage receives: the run id, the clock and which sources fetched completely.

    The postings themselves are in `raw_posting` (tagged with `run_id`); a stage reads them from
    the database in bounded chunks rather than receiving them in memory (SPEC-004 FR-3).
    """

    run_id: str
    now: Callable[[], datetime]
    complete: Mapping[str, bool] = field(default_factory=dict)  # per source; absent means partial


class Stage(Protocol):
    """One pipeline step. `run` executes inside the runner's transaction for this stage."""

    name: str

    def run(self, conn: Connection, ctx: StageContext) -> dict[str, int]: ...


class NormaliseSettings(Protocol):
    @property
    def description_max_chars(self) -> int: ...

    @property
    def raw_retention_days(self) -> int: ...


class NormaliseStage:
    """Normalise the run's stored (already PII-stripped) postings into the clean layer.

    Idempotent: a posting whose job exists only moves `last_seen_at`, so a resumed run can run
    this stage again (SPEC-004 FR-4).
    """

    name = "normalise"

    def __init__(self, settings: NormaliseSettings) -> None:
        self._settings = settings

    def run(self, conn: Connection, ctx: StageContext) -> dict[str, int]:
        counts = normalise_run(
            conn, ctx.run_id, description_max_chars=self._settings.description_max_chars
        )
        return {
            "received": counts.received,
            "normalised": counts.normalised,
            "existing": counts.existing,
            "rejected": counts.rejected_postings,
        }


def declared_hosts(connector: Connector) -> frozenset[str]:
    """The hosts a connector declared (`allowed_hosts`); empty when it declared none (T-25)."""
    return frozenset(str(h).lower() for h in getattr(connector, "allowed_hosts", None) or ())


def _hosts_for_run(connector: Connector, employers: tuple[Employer, ...]) -> frozenset[str] | None:
    """Hosts for this run; None when the connector declares none (refused, T-25).

    A connector whose hosts depend on the employer registry (Personio tenants) offers
    `hosts_for(employers)`; with no employers that is an empty set, which is allowed (nothing to
    fetch) and leaves the client unable to reach any host.
    """
    hosts_for = getattr(connector, "hosts_for", None)
    if callable(hosts_for):
        return frozenset(str(h).lower() for h in hosts_for(employers))
    return declared_hosts(connector) or None


def _error_result(
    source_id: str, exc: Exception, stats: FetchStats, postings: int, started: float
) -> SourceResult:
    if isinstance(exc, ConnectorError):
        reason = f"{type(exc).__name__}: {exc.message}"
    else:
        reason = UNEXPECTED_ERROR_REASON.format(error_type=type(exc).__name__)
    stats.mark_incomplete(reason)
    return SourceResult(
        source_id=source_id,
        status=SourceStatus.DEGRADED if postings else SourceStatus.FAILED,
        reason=reason,
        error_type=type(exc).__name__,
        postings=postings,
        pages=stats.pages_fetched,
        complete=False,
        duration_seconds=time.monotonic() - started,
    )


async def _collect(connector: Connector, ctx: FetchContext, into: PostingBuffer) -> None:
    async for posting in connector.fetch(ctx):
        into.add(posting, ctx.stats.pages_fetched)


def _client_for(
    connector: Connector, http: HttpClient, hosts: frozenset[str], employers: tuple[Employer, ...]
) -> SourceClient:
    """The connector's own client when it builds one (it may raise the body cap), else a bound one.

    The client is cached per source, so the first caller wins: building it here keeps the
    connector's settings (the sponsor register's larger body cap) for the reference refresh.
    """
    policy = connector.policy
    build = getattr(connector, "build_client", None)
    if callable(build):
        client: SourceClient = (
            build(http, employers) if hasattr(connector, "hosts_for") else build(http)
        )
        return client
    return http.for_source(
        policy.source_id,
        policy.rate_limit,
        allowed_hosts=hosts,
        checks_robots_txt=policy.checks_robots_txt,
    )


async def fetch_source(
    connector: Connector,
    http: HttpClient,
    *,
    run_id: str,
    employers: tuple[Employer, ...],
    max_postings: int | None,
    now: Callable[[], datetime],
    deadline_seconds: float | None = None,
    sink: PostingSink | None = None,
    batch_size: int = DEFAULT_BATCH_SIZE,
    board_names: dict[str, str] | None = None,
) -> tuple[SourceResult, list[RawPosting]]:
    """Fetch one source with a client bound to its declared hosts; never raises on a bad source.

    `deadline_seconds` caps the whole fetch, rate-limiter waits included. A source that runs out
    of time keeps the postings it already produced and is reported degraded (failed if none), so
    one slow source cannot stall the run. `None` means no limit.

    With a `sink` the postings are written to the database in batches of at most `batch_size` as
    they arrive and the returned list is empty (memory stays flat); without one they are returned
    (dry runs). A database failure raises `PersistenceError`: it is not the source's fault.

    `board_names`, when given, is filled by ATS connectors with the company name each board's own
    response states, keyed by board slug (the board check; nothing is stored from it).
    """
    policy = connector.policy
    source_id = policy.source_id
    started = time.monotonic()
    hosts = _hosts_for_run(connector, employers)
    if hosts is None:
        error = PolicyViolation("connector declares no allowed_hosts (T-25)", source=source_id)
        logger.error("source refused: no declared hosts", extra={"source": source_id})
        return _error_result(source_id, error, FetchStats(), 0, started), []
    client = _client_for(connector, http, hosts, employers)
    ctx = FetchContext(
        http=client,
        run_id=run_id,
        employers=employers,
        max_postings=max_postings,
        now=now,
        board_names=board_names,
    )
    buffer = PostingBuffer(source_id, sink, batch_size)
    logger.info("source started", extra={"source": source_id})
    scope = asyncio.timeout(deadline_seconds)
    failure: Exception | None = None
    try:
        async with scope:
            await _collect(connector, ctx, buffer)
    except PersistenceError:
        raise
    except Exception as exc:  # noqa: BLE001 - isolation boundary: one source must not stop the run
        failure = exc
        if scope.expired():
            failure = SourceDeadlineExceeded(
                f"deadline of {deadline_seconds:g}s exceeded after {buffer.total} postings "
                f"and {ctx.stats.pages_fetched} pages",
                source=source_id,
            )
        logger.warning(
            "source failed", extra={"source": source_id, "error_type": type(failure).__name__}
        )
    buffer.flush(ctx.stats.pages_fetched)  # keep what a failed or cut-off fetch already yielded
    if failure is not None:
        return _error_result(source_id, failure, ctx.stats, buffer.total, started), buffer.kept
    complete = ctx.stats.complete
    logger.info(
        "source finished",
        extra={"source": source_id, "postings": buffer.total, "pages": ctx.stats.pages_fetched},
    )
    return (
        SourceResult(
            source_id=source_id,
            status=SourceStatus.OK if complete else SourceStatus.DEGRADED,
            reason=None if complete else "; ".join(ctx.stats.incomplete_reasons),
            postings=buffer.total,
            pages=ctx.stats.pages_fetched,
            complete=complete,
            duration_seconds=time.monotonic() - started,
        ),
        buffer.kept,
    )
