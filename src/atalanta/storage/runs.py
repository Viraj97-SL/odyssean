"""Run lock, run state and per-source status (NFR-3).

`run_session` makes a run exclusive and recorded: it takes the single `run_lock` row, writes the
`run` row, and on exit records the outcome and releases the lock. The lock has a lease so a run
that was killed without cleanup does not block the next one forever; the next run marks it
`abandoned`. Each pipeline stage writes inside `RunHandle.transaction()`, which commits on
success and rolls back on any exception, so a crash never leaves a half-written stage.

A run is expected to finish well inside the lease (default 12 hours). A long run can call
`RunHandle.heartbeat()` to push the lease forward; if the lock was taken over meanwhile, the
heartbeat raises `RunLockLostError` so the run stops instead of racing a second one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import Connection, Engine, insert, select, update
from sqlalchemy.exc import IntegrityError

from atalanta.storage.tables import run, run_lock, source_status

LOCK_ID: Final = 1
DEFAULT_LEASE: Final = timedelta(hours=12)
MAX_ERROR_MESSAGE_CHARS: Final = 500
SUCCESS_STATUSES: Final = frozenset({"ok", "degraded"})
Clock = Callable[[], datetime]


class RunStatus(StrEnum):
    RUNNING = "running"
    OK = "ok"
    DEGRADED = "degraded"
    FAILED = "failed"
    ABANDONED = "abandoned"


class RunAlreadyActiveError(RuntimeError):
    """Another run holds the lock."""


class RunLockLostError(RuntimeError):
    """This run's lease expired and another run took the lock over."""


def _utc_now() -> datetime:
    return datetime.now(UTC)


class RunHandle:
    """What a running pipeline gets: its id, stage transactions and the outcome to record."""

    def __init__(
        self,
        engine: Engine,
        run_id: str,
        *,
        now: Clock | None = None,
        lease: timedelta = DEFAULT_LEASE,
    ) -> None:
        self._engine = engine
        self._now = now or _utc_now
        self._lease = lease
        self.run_id = run_id
        self.status = RunStatus.OK
        self.report: dict[str, Any] | None = None

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        """One stage's writes: committed together, or rolled back if anything raises."""
        with self._engine.begin() as conn:
            yield conn

    def heartbeat(self) -> None:
        """Extend the lease from now; raises `RunLockLostError` if the lock is no longer ours."""
        with self._engine.begin() as conn:
            extended = conn.execute(
                update(run_lock)
                .where(run_lock.c.id == LOCK_ID, run_lock.c.run_id == self.run_id)
                .values(expires_at=self._now() + self._lease)
            )
        if extended.rowcount != 1:
            raise RunLockLostError(f"run {self.run_id} no longer holds the run lock")

    def set_outcome(self, status: RunStatus, report: dict[str, Any] | None = None) -> None:
        """Choose the final status (default `ok`) and attach the run report."""
        self.status = status
        self.report = report


def _take_over_expired(conn: Connection, run_id: str, now: datetime, expires: datetime) -> bool:
    holder = conn.execute(
        select(run_lock.c.run_id).where(run_lock.c.id == LOCK_ID, run_lock.c.expires_at < now)
    ).scalar_one_or_none()
    if holder is None:
        return False
    taken = conn.execute(
        update(run_lock)
        .where(run_lock.c.id == LOCK_ID, run_lock.c.expires_at < now)
        .values(run_id=run_id, acquired_at=now, expires_at=expires)
    )
    if taken.rowcount != 1:
        return False
    conn.execute(
        update(run)
        .where(run.c.run_id == holder, run.c.status == RunStatus.RUNNING)
        .values(status=RunStatus.ABANDONED, finished_at=now)
    )
    return True


def _acquire(engine: Engine, run_id: str, now: datetime, lease: timedelta) -> None:
    expires = now + lease
    with engine.begin() as conn:
        if not _take_over_expired(conn, run_id, now, expires):
            try:
                with conn.begin_nested():
                    conn.execute(
                        insert(run_lock).values(
                            id=LOCK_ID, run_id=run_id, acquired_at=now, expires_at=expires
                        )
                    )
            except IntegrityError:
                holder = conn.execute(select(run_lock.c.run_id)).scalar_one_or_none()
                raise RunAlreadyActiveError(f"run {holder} is already in progress") from None
        conn.execute(insert(run).values(run_id=run_id, started_at=now, status=RunStatus.RUNNING))


def _release(
    engine: Engine,
    run_id: str,
    finished: datetime,
    status: RunStatus,
    report: dict[str, Any] | None,
) -> None:
    with engine.begin() as conn:
        conn.execute(
            update(run)
            .where(run.c.run_id == run_id)
            .values(status=status, finished_at=finished, report=report)
        )
        conn.execute(run_lock.delete().where(run_lock.c.id == LOCK_ID, run_lock.c.run_id == run_id))


@contextmanager
def run_session(
    engine: Engine,
    *,
    run_id: str,
    now: Clock = _utc_now,
    lease: timedelta = DEFAULT_LEASE,
) -> Iterator[RunHandle]:
    """Hold the run lock for the duration of the block and record the run.

    Raises `RunAlreadyActiveError` if another unexpired run holds the lock. If the block raises, the
    run is recorded as `failed` (with the exception type only) and the exception propagates.
    """
    _acquire(engine, run_id, now(), lease)
    handle = RunHandle(engine, run_id, now=now, lease=lease)
    try:
        yield handle
    except BaseException as exc:
        _release(engine, run_id, now(), RunStatus.FAILED, {"error_type": type(exc).__name__})
        raise
    _release(engine, run_id, now(), handle.status, handle.report)


def record_source_result(
    conn: Connection,
    source_id: str,
    run_id: str,
    status: str,
    at: datetime,
    *,
    error_type: str | None = None,
    error_message: str | None = None,
    counts: dict[str, Any] | None = None,
) -> None:
    """Store the latest result for a source; failures count up, a success resets the streak."""
    previous = (
        conn.execute(select(source_status).where(source_status.c.source_id == source_id))
        .mappings()
        .one_or_none()
    )
    failures = previous["consecutive_failures"] if previous else 0
    last_success = previous["last_success_at"] if previous else None
    if status in SUCCESS_STATUSES:
        failures, last_success = 0, at
    elif status == "failed":
        failures += 1
    values = {
        "last_run_id": run_id,
        "status": status,
        "last_attempt_at": at,
        "last_success_at": last_success,
        "consecutive_failures": failures,
        "error_type": error_type,
        "error_message": (error_message or "")[:MAX_ERROR_MESSAGE_CHARS] or None,
        "counts": counts,
    }
    if previous is None:
        conn.execute(insert(source_status).values(source_id=source_id, **values))
    else:
        conn.execute(
            update(source_status).where(source_status.c.source_id == source_id).values(**values)
        )
