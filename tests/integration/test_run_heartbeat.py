"""NFR-3, PLAN-001 section 12 item 17: heartbeat keeps a long run's lock; a lost lock stops it."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select

from odyssean.storage.runs import RunAlreadyActiveError, RunLockLostError, run_session
from odyssean.storage.tables import metadata, run_lock

T0 = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
LEASE = timedelta(minutes=10)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


def _expiry(engine: Engine) -> datetime:
    with engine.connect() as conn:
        expires: datetime = conn.execute(select(run_lock.c.expires_at)).scalar_one()
    return expires


def _second_run_at(engine: Engine, at: datetime) -> None:
    with run_session(engine, run_id="r2", now=lambda: at, lease=LEASE):
        pass


def test_heartbeat_extends_the_lease_so_a_long_run_is_not_taken_over(engine: Engine) -> None:
    clock = [T0]
    with run_session(engine, run_id="r1", now=lambda: clock[0], lease=LEASE) as handle:
        clock[0] = T0 + timedelta(minutes=9)
        handle.heartbeat()
        assert _expiry(engine) == T0 + timedelta(minutes=19)
        with pytest.raises(RunAlreadyActiveError):
            _second_run_at(engine, T0 + timedelta(minutes=15))  # past the original lease


def test_heartbeat_after_takeover_raises(engine: Engine) -> None:
    clock = [T0]
    with run_session(engine, run_id="r1", now=lambda: clock[0], lease=LEASE) as handle:
        _second_run_at(engine, T0 + timedelta(minutes=11))  # takes over the expired lease
        with pytest.raises(RunLockLostError):
            handle.heartbeat()
        handle.set_outcome(handle.status)
