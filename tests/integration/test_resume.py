"""SPEC-004 FR-4: a failed or abandoned run is resumed without re-fetching finished sources."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, func, select

from odyssean.pipeline.runner import RunConfig, run_pipeline
from odyssean.pipeline.stage import NormaliseStage
from odyssean.storage.run_sources import load_sources
from odyssean.storage.runs import RunNotResumableError, RunStatus
from odyssean.storage.tables import job, metadata, raw_posting, run
from pipeline_fakes import NOW, Crash, PagedConnector, make_http, make_registry

CONFIG = RunConfig(
    description_max_chars=15_000, raw_retention_days=90, fetch_batch_size=10, now=lambda: NOW
)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


async def _run(engine: Engine, *connectors: Any, run_id: str = "r1", resume: bool = False) -> Any:
    registry = make_registry(*connectors)
    async with make_http() as http:
        return await run_pipeline(
            engine,
            registry,
            http,
            run_id=run_id,
            config=CONFIG,
            stages=[NormaliseStage(CONFIG)],
            resume=resume,
        )


def _count(engine: Engine, table: Any, *where: Any) -> int:
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(table).where(*where)).scalar_one())


async def _crashed_run(engine: Engine) -> tuple[PagedConnector, PagedConnector]:
    """Source `alpha` finishes; source `beta` dies after 25 postings (two batches committed)."""
    alpha = PagedConnector("alpha", count=30, per_page=10)
    beta = PagedConnector("beta", count=40, per_page=10, crash_after=25)
    with pytest.raises(Crash):
        await _run(engine, alpha, beta)
    return alpha, beta


async def test_resume_skips_finished_sources_and_refetches_the_rest(engine: Engine) -> None:
    """AC-5: alpha is not fetched again, beta's partial rows are replaced, totals are right."""
    alpha, _ = await _crashed_run(engine)
    with engine.connect() as conn:
        assert conn.execute(select(run.c.status)).scalar_one() == RunStatus.FAILED
    partial = _count(engine, raw_posting, raw_posting.c.source == "beta")
    assert 0 < partial < 40  # committed batches survived the crash
    statuses = {r.source: r.status for r in load_sources(engine, "r1")}
    assert statuses["alpha"] == "ok"
    assert statuses["beta"] == "running"

    alpha_again = PagedConnector("alpha", count=30, per_page=10)
    beta_again = PagedConnector("beta", count=40, per_page=10)
    result = await _run(engine, alpha_again, beta_again, resume=True)

    assert alpha_again.fetches == 0
    assert beta_again.fetches == 1
    assert result.status is RunStatus.OK
    assert _count(engine, raw_posting, raw_posting.c.source == "beta") == 40
    assert _count(engine, raw_posting, raw_posting.c.source == "alpha") == 30
    assert _count(engine, job) == 70  # the same as an uninterrupted run
    assert {r.source: r.status for r in load_sources(engine, "r1")} == {"alpha": "ok", "beta": "ok"}
    assert [s.source_id for s in result.sources] == ["alpha", "beta"]
    assert alpha.fetches == 1


async def test_resumed_run_keeps_its_start_and_reuses_its_id(engine: Engine) -> None:
    await _crashed_run(engine)
    result = await _run(
        engine,
        PagedConnector("alpha", count=30, per_page=10),
        PagedConnector("beta", count=40, per_page=10),
        resume=True,
    )
    assert result.started_at == NOW
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(run)).scalar_one() == 1


async def test_resuming_again_after_success_changes_nothing(engine: Engine) -> None:
    """NFR-3: once resumed to ok, a second resume is refused and the data is untouched."""
    await _crashed_run(engine)
    await _run(
        engine,
        PagedConnector("alpha", count=30, per_page=10),
        PagedConnector("beta", count=40, per_page=10),
        resume=True,
    )
    with pytest.raises(RunNotResumableError):
        await _run(engine, PagedConnector("alpha", count=30, per_page=10), resume=True)
    assert _count(engine, job) == 70


async def test_resume_of_a_finished_run_is_refused(engine: Engine) -> None:
    """AC-5: a run that finished ok has nothing to resume."""
    await _run(engine, PagedConnector("alpha", count=3, per_page=10))
    with pytest.raises(RunNotResumableError, match="already finished"):
        await _run(engine, PagedConnector("alpha", count=3, per_page=10), resume=True)


async def test_resume_of_an_unknown_run_is_refused(engine: Engine) -> None:
    with pytest.raises(RunNotResumableError, match="does not exist"):
        await _run(engine, PagedConnector("alpha", count=3, per_page=10), resume=True)


async def test_failed_source_is_retried_on_resume(engine: Engine) -> None:
    """A source that failed (not just one that was cut off) is fetched again."""
    from odyssean.domain.errors import SourceUnavailable
    from pipeline_fakes import FakeConnector

    first = await _run(
        engine,
        PagedConnector("alpha", count=5, per_page=10),
        FakeConnector("beta", count=0, error=SourceUnavailable("down", source="beta")),
    )
    assert first.status is RunStatus.DEGRADED
    second = await _run(
        engine,
        PagedConnector("alpha", count=5, per_page=10),
        FakeConnector("beta", count=2),
        resume=True,
    )
    assert second.status is RunStatus.OK
    assert _count(engine, raw_posting, raw_posting.c.source == "beta") == 2
