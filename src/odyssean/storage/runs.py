"""Run lock, run state and per-source status (NFR-3).

`run_session` makes a run exclusive and recorded: it takes the single `run_lock` row, writes the
`run` row, and on exit records the outcome and releases the lock. The lock has a lease so a run
that was killed without cleanup does not block the next one forever; the next run marks it
`abandoned`. Each pipeline stage writes inside `RunHandle.transaction()`, which commits on
success and rolls back on any exception, so a crash never leaves a half-written stage.

The lease is short (default 30 minutes) so a crashed run blocks the next one for at most that
long. A background thread extends it every third of the lease while the run is alive, however
long a source takes; if the lock was taken over meanwhile, `RunHandle.heartbeat()` raises
`RunLockLostError` so the run stops instead of racing a second one. A run that failed or was
abandoned can be resumed under the same id (`run_session(..., resume=True)`, SPEC-004 FR-4).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Final

from sqlalchemy import Connection, Engine, delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from odyssean.storage.tables import run, run_lock, source_status

LOCK_ID: Final = 1
DEFAULT_LEASE: Final = timedelta(minutes=30)
HEARTBEATS_PER_LEASE: Final = 3
logger = logging.getLogger("odyssean.storage")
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


class RunNotResumableError(RuntimeError):
    """The run to resume does not exist or already finished `ok`."""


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
        self.lock_lost = False  # set by the background heartbeat when the lock was taken over

    @property
    def engine(self) -> Engine:
        return self._engine

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        """One stage's writes: committed together, or rolled back if anything raises."""
        with self._engine.begin() as conn:
            yield conn

    def ensure_lock(self) -> None:
        """Raise `RunLockLostError` if the heartbeat found the lock taken over (FR-5)."""
        if self.lock_lost:
            raise RunLockLostError(f"run {self.run_id} lost the run lock; stopping")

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
        .where(run.c.run_id == holder, run.c.run_id != run_id, run.c.status == RunStatus.RUNNING)
        .values(status=RunStatus.ABANDONED, finished_at=now)
    )
    return True


def force_unlock(engine: Engine, now: datetime | None = None) -> str | None:
    """Release the run lock whatever its lease says; the holder's run becomes `abandoned`.

    For an operator who knows the holder is dead (a killed container) and will not wait for the
    lease to lapse. Returns the run id that held the lock, or None when nothing was locked. A
    live holder's next heartbeat then raises `RunLockLostError`, so it stops instead of racing.
    """
    stamp = now or _utc_now()
    with engine.begin() as conn:
        holder = conn.execute(
            select(run_lock.c.run_id).where(run_lock.c.id == LOCK_ID)
        ).scalar_one_or_none()
        if holder is None:
            return None
        conn.execute(delete(run_lock).where(run_lock.c.id == LOCK_ID))
        conn.execute(
            update(run)
            .where(run.c.run_id == holder, run.c.status == RunStatus.RUNNING)
            .values(status=RunStatus.ABANDONED, finished_at=stamp)
        )
    return str(holder)


def _claim_for_resume(conn: Connection, run_id: str) -> None:
    """Flip a not-ok run back to `running` in the same transaction that takes the lock, so two
    resumes of one run cannot both pass (the loser sees rowcount 0 and is refused)."""
    claimed = conn.execute(
        update(run)
        .where(run.c.run_id == run_id, run.c.status != RunStatus.OK)
        .values(status=RunStatus.RUNNING, finished_at=None)
    )
    if claimed.rowcount == 1:
        return
    exists = conn.execute(select(run.c.run_id).where(run.c.run_id == run_id)).first()
    if exists is None:
        raise RunNotResumableError(f"run {run_id} does not exist")
    raise RunNotResumableError(f"run {run_id} already finished ok; start a new run")


def _acquire(
    engine: Engine, run_id: str, now: datetime, lease: timedelta, *, resume: bool = False
) -> None:
    expires = now + lease
    with engine.begin() as conn:
        if resume:
            _claim_for_resume(conn, run_id)  # first: a refusal must not have touched the lock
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
        if not resume:
            conn.execute(
                insert(run).values(run_id=run_id, started_at=now, status=RunStatus.RUNNING)
            )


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
            .where(run.c.run_id == run_id, run.c.status == RunStatus.RUNNING)
            .values(status=status, finished_at=finished, report=report)
        )
        conn.execute(run_lock.delete().where(run_lock.c.id == LOCK_ID, run_lock.c.run_id == run_id))


class _KeepAlive:
    """Extends the lease on a timer, on its own thread, until stopped (FR-5)."""

    def __init__(self, handle: RunHandle, interval_seconds: float) -> None:
        self._handle = handle
        self._interval = interval_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="odyssean-heartbeat", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=self._interval + 5)

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self._handle.heartbeat()
            except RunLockLostError:
                self._handle.lock_lost = True
                logger.error("run lock lost", extra={"run_id": self._handle.run_id})
                return
            except Exception as exc:  # noqa: BLE001 - a dead heartbeat lets another run take over
                logger.warning("heartbeat failed", extra={"error_type": type(exc).__name__})


@contextmanager
def run_session(
    engine: Engine,
    *,
    run_id: str,
    now: Clock = _utc_now,
    lease: timedelta = DEFAULT_LEASE,
    resume: bool = False,
    keep_alive: bool = True,
) -> Iterator[RunHandle]:
    """Hold the run lock for the duration of the block and record the run.

    Raises `RunAlreadyActiveError` if another unexpired run holds the lock. If the block raises, the
    run is recorded as `failed` (with the exception type only) and the exception propagates.
    With `resume`, an existing `failed`, `abandoned`, `degraded` or stale `running` run with this
    id is continued (`RunNotResumableError` if it is missing or already `ok`). While the block
    runs, a background thread keeps the lease alive unless `keep_alive` is false.
    """
    _acquire(engine, run_id, now(), lease, resume=resume)
    handle = RunHandle(engine, run_id, now=now, lease=lease)
    beat = _KeepAlive(handle, lease.total_seconds() / HEARTBEATS_PER_LEASE) if keep_alive else None
    if beat is not None:
        beat.start()
    try:
        yield handle
    except BaseException as exc:
        if beat is not None:
            beat.stop()
        _release(engine, run_id, now(), RunStatus.FAILED, {"error_type": type(exc).__name__})
        raise
    if beat is not None:
        beat.stop()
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
