"""NFR-3: one run at a time, a crash leaves the database consistent; run and source state."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Connection, Engine, func, insert, select

from atalanta.config.settings import Settings
from atalanta.storage.engine import create_db_engine
from atalanta.storage.runs import (
    RunAlreadyActiveError,
    RunStatus,
    record_source_result,
    run_session,
)
from atalanta.storage.tables import metadata, raw_posting, run, run_lock, source_status

T0 = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    eng = create_db_engine(Settings(_env_file=None, data_dir=tmp_path))
    metadata.create_all(eng)
    return eng


def _run_row(engine: Engine, run_id: str) -> dict[str, object]:
    with engine.connect() as conn:
        return dict(conn.execute(select(run).where(run.c.run_id == run_id)).mappings().one())


def _start(engine: Engine, run_id: str, at: datetime) -> None:
    with run_session(engine, run_id=run_id, now=lambda: at):
        pytest.fail("this run must not start")


def _add_raw(conn: Connection, retain_until: datetime) -> None:
    conn.execute(
        insert(raw_posting).values(
            run_id="r1",
            source="s",
            source_job_id="1",
            fetched_at=T0,
            retain_until=retain_until,
            payload={},
        )
    )


def _crash_in_stage(engine: Engine) -> None:
    with run_session(engine, run_id="r1", now=lambda: T0) as handle, handle.transaction() as conn:
        _add_raw(conn, T0 + timedelta(days=90))
        raise RuntimeError("boom")


def _fail_after_stage(engine: Engine) -> None:
    with run_session(engine, run_id="r1", now=lambda: T0) as handle:
        with handle.transaction() as conn:
            _add_raw(conn, T0)
        raise RuntimeError("later stage")


def _simulate_killed_run(engine: Engine, run_id: str, lease: timedelta) -> None:
    """Leave behind what a process killed mid-run leaves: a running row and a held lock."""
    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id=run_id, started_at=T0, status=RunStatus.RUNNING))
        conn.execute(
            insert(run_lock).values(id=1, run_id=run_id, acquired_at=T0, expires_at=T0 + lease)
        )


def _lock_count(engine: Engine) -> int:
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(run_lock)).scalar_one()


def test_run_is_recorded_and_lock_released(engine: Engine) -> None:
    with run_session(engine, run_id="r1", now=lambda: T0) as handle:
        assert handle.run_id == "r1"
        assert _run_row(engine, "r1")["status"] == RunStatus.RUNNING
        assert _lock_count(engine) == 1
    row = _run_row(engine, "r1")
    assert row["status"] == RunStatus.OK
    assert row["started_at"] == T0
    assert row["finished_at"] is not None
    assert _lock_count(engine) == 0


def test_second_run_refused(engine: Engine) -> None:
    """NFR-3: while one run holds the lock a second is refused with a clear error."""
    with run_session(engine, run_id="r1", now=lambda: T0):
        with pytest.raises(RunAlreadyActiveError, match="r1"):
            _start(engine, "r2", T0 + timedelta(minutes=5))
        with engine.connect() as conn:
            assert conn.execute(select(run.c.run_id)).scalars().all() == ["r1"]


def test_lock_is_free_again_after_a_run(engine: Engine) -> None:
    with run_session(engine, run_id="r1", now=lambda: T0):
        pass
    with run_session(engine, run_id="r2", now=lambda: T0 + timedelta(minutes=1)):
        pass
    assert _run_row(engine, "r2")["status"] == RunStatus.OK


def test_crash_rolls_back(engine: Engine) -> None:
    """NFR-3: an exception inside a stage rolls the stage back, fails the run, frees the lock."""
    with pytest.raises(RuntimeError, match="boom"):
        _crash_in_stage(engine)
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(raw_posting)).scalar_one() == 0
    row = _run_row(engine, "r1")
    assert row["status"] == RunStatus.FAILED
    assert row["report"] == {"error_type": "RuntimeError"}
    assert _lock_count(engine) == 0


def test_committed_stage_survives_a_later_failure(engine: Engine) -> None:
    """Transactions are per stage: a finished stage stays when a later one fails."""
    with pytest.raises(RuntimeError, match="later stage"):
        _fail_after_stage(engine)
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(raw_posting)).scalar_one() == 1


def test_outcome_and_report_can_be_set(engine: Engine) -> None:
    with run_session(engine, run_id="r1", now=lambda: T0) as handle:
        handle.set_outcome(RunStatus.DEGRADED, {"sources": {"a": "failed"}})
    row = _run_row(engine, "r1")
    assert row["status"] == RunStatus.DEGRADED
    assert row["report"] == {"sources": {"a": "failed"}}


def test_expired_lock_from_a_killed_process_is_taken_over(engine: Engine) -> None:
    """A run killed without cleanup is marked abandoned once its lease has expired."""
    lease = timedelta(hours=1)
    _simulate_killed_run(engine, "dead", lease)
    later = T0 + timedelta(hours=2)
    with run_session(engine, run_id="r2", now=lambda: later, lease=lease):
        assert _run_row(engine, "dead")["status"] == RunStatus.ABANDONED
    assert _run_row(engine, "r2")["status"] == RunStatus.OK
    assert _lock_count(engine) == 0


def test_unexpired_lock_is_not_taken_over(engine: Engine) -> None:
    _simulate_killed_run(engine, "alive", timedelta(hours=1))
    with pytest.raises(RunAlreadyActiveError):
        _start(engine, "r2", T0 + timedelta(minutes=59))


def test_source_status_upsert(engine: Engine) -> None:
    """Per-source state is kept as the latest result, not a history."""
    with run_session(engine, run_id="r1", now=lambda: T0) as handle, handle.transaction() as conn:
        record_source_result(conn, "greenhouse", "r1", "ok", T0, counts={"postings": 12})
    week = T0 + timedelta(days=7)
    with run_session(engine, run_id="r2", now=lambda: week) as handle, handle.transaction() as conn:
        record_source_result(
            conn,
            "greenhouse",
            "r2",
            "failed",
            T0 + timedelta(days=7),
            error_type="SourceUnavailable",
            error_message="HTTP 503",
        )
    with engine.connect() as conn:
        row = conn.execute(select(source_status)).mappings().one()
    assert row["status"] == "failed"
    assert row["last_run_id"] == "r2"
    assert row["last_success_at"] == T0  # a failure does not erase the last success
    assert row["error_type"] == "SourceUnavailable"
    assert row["consecutive_failures"] == 1
