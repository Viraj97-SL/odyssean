"""Review fixes for SPEC-004: dropped connections, lost locks, sibling cancellation, executor."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import OperationalError

from odyssean.config.settings import Settings
from odyssean.domain.raw import RawPosting
from odyssean.pipeline.runner import RunConfig, run_pipeline
from odyssean.pipeline.sink import PersistenceError, PostingSink
from odyssean.pipeline.stage import NormaliseStage
from odyssean.storage.engine import create_db_engine
from odyssean.storage.runs import (
    RunAlreadyActiveError,
    RunLockLostError,
    RunNotResumableError,
    RunStatus,
    _KeepAlive,
    force_unlock,
    run_session,
)
from odyssean.storage.tables import metadata, raw_posting, run
from pipeline_fakes import (
    NOW,
    Crash,
    FakeConnector,
    PagedConnector,
    make_http,
    make_registry,
)

CONFIG = RunConfig(
    description_max_chars=15_000, raw_retention_days=90, fetch_batch_size=10, now=lambda: NOW
)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


def _status(engine: Engine, run_id: str) -> str:
    with engine.connect() as conn:
        return str(conn.execute(select(run.c.status).where(run.c.run_id == run_id)).scalar_one())


def _stored(engine: Engine) -> int:
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(raw_posting)).scalar_one()


# -- 1: connection resilience --------------------------------------------------------------------


def test_postgres_engines_pre_ping_and_recycle_but_sqlite_does_not(tmp_path: Any) -> None:
    pg = create_db_engine(
        Settings(_env_file=None, database_url="postgresql://u:p@localhost:5432/db")
    )
    assert pg.pool._pre_ping is True
    assert pg.pool._recycle == 300
    pg.dispose()
    lite = create_db_engine(Settings(_env_file=None, data_dir=tmp_path))
    assert lite.pool._pre_ping is False
    lite.dispose()


class _FlakyEngine:
    """Delegates to a real engine but fails the first `failures` calls to `begin`."""

    def __init__(self, real: Engine, failures: int) -> None:
        self._real, self.failures, self.calls = real, failures, 0

    def begin(self) -> Any:
        self.calls += 1
        if self.calls <= self.failures:
            raise OperationalError("INSERT", {}, Exception("server closed the connection"))
        return self._real.begin()


def _batch() -> list[RawPosting]:
    return [
        RawPosting(
            source="s", source_job_id=f"j{n}", fetched_at=NOW, title="ML Engineer",
            company_name="Acme", location_raw="London", source_url=f"https://x.test/{n}",
            description="d",
        )
        for n in range(3)
    ]  # fmt: skip


def _prepared(engine: Engine) -> None:
    from sqlalchemy import insert

    from odyssean.storage.tables import run_source

    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id="r1", started_at=NOW, status="running"))
        conn.execute(insert(run_source).values(run_id="r1", source="s", status="running"))


def test_a_batch_is_retried_once_after_a_dropped_connection(engine: Engine) -> None:
    _prepared(engine)
    flaky = _FlakyEngine(engine, failures=1)
    PostingSink(flaky, "r1", retention_days=90).write_batch(  # type: ignore[arg-type]
        "s", _batch(), pages=1, total=3
    )
    assert flaky.calls == 2
    assert _stored(engine) == 3


def test_a_second_connection_failure_becomes_a_persistence_error(engine: Engine) -> None:
    _prepared(engine)
    flaky = _FlakyEngine(engine, failures=2)
    with pytest.raises(PersistenceError, match="OperationalError"):
        PostingSink(flaky, "r1", retention_days=90).write_batch(  # type: ignore[arg-type]
            "s", _batch(), pages=1, total=3
        )
    assert _stored(engine) == 0


# -- 2 and 4: lost lock, sibling cancellation -----------------------------------------------------


class SlowPaged(PagedConnector):
    """A paged connector that yields to the loop between postings."""

    async def fetch(self, ctx: Any) -> AsyncIterator[RawPosting]:
        async for posting in super().fetch(ctx):
            await asyncio.sleep(0.02)
            yield posting


async def test_a_run_that_lost_its_lock_stops_and_stays_abandoned(engine: Engine) -> None:
    config = replace(
        CONFIG,
        lease=timedelta(seconds=1.5),
        now=lambda: datetime.now(UTC),
    )
    taken = threading.Event()

    def take_lock(page: int) -> None:
        if page == 3 and not taken.is_set():
            taken.set()
            force_unlock(engine)  # another process took over: this run is now abandoned

    connectors: list[Any] = [SlowPaged("slow", count=2000, per_page=10, on_page=take_lock)]
    async with make_http() as http:
        with pytest.raises(RunLockLostError):
            await run_pipeline(
                engine, make_registry(*connectors), http, run_id="r1", config=config,
                stages=[NormaliseStage(config)],
            )  # fmt: skip
    stored = _stored(engine)
    assert 0 < stored < 2000
    await asyncio.sleep(0.2)
    assert _stored(engine) == stored  # nothing is written after the failure
    assert _status(engine, "r1") == RunStatus.ABANDONED  # not overwritten with failed


def test_release_does_not_overwrite_a_status_set_by_another_run(engine: Engine) -> None:
    with run_session(engine, run_id="r1", keep_alive=False) as handle:
        force_unlock(engine)  # the new holder marked us abandoned
        handle.set_outcome(RunStatus.OK, None)
    assert _status(engine, "r1") == RunStatus.ABANDONED


async def test_a_failing_source_cancels_its_siblings(engine: Engine) -> None:
    connectors: list[Any] = [
        SlowPaged("sibling", count=2000, per_page=10),
        PagedConnector("crasher", count=10, per_page=5, crash_after=3),
    ]
    async with make_http() as http:
        with pytest.raises(Crash):
            await run_pipeline(
                engine, make_registry(*connectors), http, run_id="r1", config=CONFIG,
                stages=[NormaliseStage(CONFIG)],
            )  # fmt: skip
    stored = _stored(engine)
    await asyncio.sleep(0.3)
    assert _stored(engine) == stored  # the sibling stopped writing when the run failed
    assert stored < 2000


# -- 6: heartbeat ---------------------------------------------------------------------------------


def test_heartbeat_thread_survives_an_unexpected_exception() -> None:
    beats: list[int] = []

    class Handle:
        run_id = "r"
        lock_lost = False

        def heartbeat(self) -> None:
            beats.append(1)
            if len(beats) == 1:
                raise RuntimeError("not a database error")

    keep = _KeepAlive(Handle(), 0.05)  # type: ignore[arg-type]
    keep.start()
    deadline = threading.Event()
    deadline.wait(0.5)
    keep.stop()
    assert len(beats) >= 3  # it kept beating after the first beat raised


# -- 8: resume race -------------------------------------------------------------------------------


def test_a_refused_resume_leaves_the_run_unchanged(engine: Engine) -> None:
    from sqlalchemy import insert

    with engine.begin() as conn:
        conn.execute(insert(run).values(run_id="x", started_at=NOW, status="failed"))
    with run_session(engine, run_id="holder", keep_alive=False):
        with (
            pytest.raises(RunAlreadyActiveError),
            run_session(engine, run_id="x", resume=True, keep_alive=False),
        ):
            pass
        assert _status(engine, "x") == RunStatus.FAILED  # claim and lock are one transaction


def test_resuming_a_missing_or_finished_run_is_refused(engine: Engine) -> None:
    with run_session(engine, run_id="done", keep_alive=False):
        pass
    for run_id in ("done", "nope"):
        with pytest.raises(RunNotResumableError), run_session(engine, run_id=run_id, resume=True):
            pass
    assert _status(engine, "done") == RunStatus.OK


# -- 9: executor ----------------------------------------------------------------------------------


async def test_default_executor_is_capped_during_the_run_and_shut_down_after(
    engine: Engine,
) -> None:
    seen: dict[str, Any] = {}

    class Probe(FakeConnector):
        async def fetch(self, ctx: Any) -> AsyncIterator[RawPosting]:
            pool = asyncio.get_running_loop()._default_executor  # type: ignore[attr-defined]
            seen["pool"], seen["workers"] = pool, pool._max_workers
            async for posting in super().fetch(ctx):
                yield posting

    async with make_http() as http:
        await run_pipeline(
            engine, make_registry(Probe("probe", count=1)), http, run_id="r1",
            config=replace(CONFIG, io_threads=3), stages=[NormaliseStage(CONFIG)],
        )  # fmt: skip
    assert seen["workers"] == 3
    assert seen["pool"]._shutdown is True
