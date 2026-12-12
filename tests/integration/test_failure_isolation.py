"""NFR-3 (AC-3, AC-14): one source down does not stop the others or lose their data."""

import httpx
import pytest
from sqlalchemy import Engine, func, select

from atalanta.pipeline.runner import RunConfig, run_pipeline
from atalanta.pipeline.stage import NormaliseStage, SourceStatus
from atalanta.storage.runs import RunStatus
from atalanta.storage.tables import job, metadata, source_status
from pipeline_fakes import NOW, FakeConnector, make_http, make_registry


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


def _down(request: httpx.Request) -> httpx.Response:
    return httpx.Response(503) if request.url.host == "down.example.com" else httpx.Response(200)


async def test_one_source_down(engine: Engine) -> None:
    """AC-3/NFR-3: a source answering 503 fails alone; the healthy source is stored and reported."""
    down = FakeConnector(
        "down", hosts=frozenset({"down.example.com"}), url="https://down.example.com/jobs"
    )
    up = FakeConnector("up", count=3, hosts=frozenset({"up.example.com"}))
    config = RunConfig(description_max_chars=15_000, raw_retention_days=90, now=lambda: NOW)
    async with make_http(_down) as http:
        result = await run_pipeline(
            engine,
            make_registry(down, up),
            http,
            run_id="r1",
            config=config,
            stages=[NormaliseStage(config)],
        )
    by_id = {s.source_id: s for s in result.sources}
    assert by_id["down"].status is SourceStatus.FAILED
    assert by_id["down"].error_type == "SourceUnavailable"
    assert by_id["up"].status is SourceStatus.OK
    assert result.status is RunStatus.DEGRADED
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(job)).scalar_one() == 3
        failures = conn.execute(
            select(source_status.c.consecutive_failures).where(source_status.c.source_id == "down")
        ).scalar_one()
    assert failures == 1
