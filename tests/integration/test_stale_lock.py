"""SPEC-004 FR-5: a crashed run never blocks the next one beyond its lease."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, insert, select

from odyssean.storage.runs import (
    DEFAULT_LEASE,
    RunAlreadyActiveError,
    RunStatus,
    run_session,
)
from odyssean.storage.tables import metadata, run, run_lock

T0 = datetime(2026, 12, 13, 3, 0, tzinfo=UTC)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


def _killed_run(engine: Engine) -> None:
    """What a process killed mid-run leaves behind, with the default lease."""
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id="dead", started_at=T0, status=RunStatus.RUNNING))
        conn.execute(
            insert(run_lock).values(
                id=1, run_id="dead", acquired_at=T0, expires_at=T0 + DEFAULT_LEASE
            )
        )


def _status(engine: Engine, run_id: str) -> str:
    with engine.connect() as conn:
        return str(conn.execute(select(run.c.status).where(run.c.run_id == run_id)).scalar_one())


def test_default_lease_is_thirty_minutes() -> None:
    assert timedelta(minutes=30) == DEFAULT_LEASE


def test_crashed_run_blocks_the_next_one_only_until_the_lease_lapses(engine: Engine) -> None:
    """AC-6: refused at 29 minutes, taken over at 31, and the dead run is marked abandoned."""
    _killed_run(engine)
    with (
        pytest.raises(RunAlreadyActiveError),
        run_session(
            engine, run_id="next", now=lambda: T0 + timedelta(minutes=29), keep_alive=False
        ),
    ):
        pytest.fail("must not start while the lease holds")
    with run_session(
        engine, run_id="next", now=lambda: T0 + timedelta(minutes=31), keep_alive=False
    ):
        assert _status(engine, "dead") == RunStatus.ABANDONED
    assert _status(engine, "next") == RunStatus.OK


def test_abandoned_run_can_be_resumed_under_its_own_id(engine: Engine) -> None:
    _killed_run(engine)
    later = T0 + timedelta(minutes=31)
    with run_session(engine, run_id="dead", now=lambda: later, resume=True, keep_alive=False):
        assert _status(engine, "dead") == RunStatus.RUNNING
    assert _status(engine, "dead") == RunStatus.OK


def test_heartbeat_thread_keeps_a_long_run_from_lapsing(engine: Engine) -> None:
    """AC-6: a run longer than its lease keeps the lock because the heartbeat thread extends it."""
    lease = timedelta(seconds=1.5)  # beats every 0.5s
    with run_session(engine, run_id="long", lease=lease):
        time.sleep(2.6)  # more than one full lease with no explicit heartbeat call
        with (
            pytest.raises(RunAlreadyActiveError),
            run_session(engine, run_id="other", lease=lease),
        ):
            pytest.fail("a live run must keep its lock")
        with engine.connect() as conn:
            expires = conn.execute(select(run_lock.c.expires_at)).scalar_one()
        assert expires > datetime.now(UTC)


def test_lock_is_released_and_thread_stopped_after_the_run(engine: Engine) -> None:
    with run_session(engine, run_id="a", lease=timedelta(seconds=30)):
        pass
    with run_session(engine, run_id="b", lease=timedelta(seconds=30)):
        pass
    assert _status(engine, "b") == RunStatus.OK


def test_force_unlock_frees_a_live_lease_and_abandons_the_holder(engine: Engine) -> None:
    from odyssean.storage.runs import force_unlock

    _killed_run(engine)
    with pytest.raises(RunAlreadyActiveError), run_session(engine, run_id="next", now=lambda: T0):
        pass  # the lease is live, so without force the new run is refused
    assert force_unlock(engine, T0) == "dead"
    assert _status(engine, "dead") == RunStatus.ABANDONED
    with run_session(engine, run_id="next", now=lambda: T0):
        pass


def test_force_unlock_with_nothing_locked_is_a_noop(engine: Engine) -> None:
    from odyssean.storage.runs import force_unlock

    assert force_unlock(engine) is None
