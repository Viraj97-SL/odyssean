"""SPEC-004 FR-1, FR-2, FR-3, FR-6: postings are stored per batch, as they are fetched."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, func, select

from odyssean.domain.raw import RawPosting
from odyssean.pipeline import sink as sink_module
from odyssean.pipeline.runner import RunConfig, run_pipeline
from odyssean.pipeline.sink import PersistenceError, PostingBuffer, PostingSink
from odyssean.pipeline.stage import NormaliseStage, SourceStatus, StageContext
from odyssean.storage.run_sources import load_sources
from odyssean.storage.runs import RunStatus
from odyssean.storage.tables import job, metadata, raw_posting, reject, run, run_source
from pipeline_fakes import NOW, FakeConnector, PagedConnector, make_http, make_registry

CONFIG = RunConfig(
    description_max_chars=15_000, raw_retention_days=90, fetch_batch_size=100, now=lambda: NOW
)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


def _raw_count(engine: Engine, source: str | None = None) -> int:
    query = select(func.count()).select_from(raw_posting)
    if source:
        query = query.where(raw_posting.c.source == source)
    with engine.connect() as conn:
        return int(conn.execute(query).scalar_one())


async def _run(engine: Engine, *connectors: Any, config: RunConfig = CONFIG) -> Any:
    registry = make_registry(*connectors)
    async with make_http() as http:
        return await run_pipeline(
            engine, registry, http, run_id="r1", config=config, stages=[NormaliseStage(config)]
        )


async def test_postings_are_visible_in_the_database_while_the_fetch_runs(engine: Engine) -> None:
    """AC-1: batches commit one by one; another connection sees them before the fetch ends."""
    seen: dict[int, int] = {}
    connector = PagedConnector(
        "paged",
        count=250,
        per_page=100,
        on_page=lambda page: seen.update({page: _raw_count(engine)}),
    )
    await _run(engine, connector)
    assert seen == {1: 0, 2: 100, 3: 200}
    assert _raw_count(engine) == 250


async def test_batch_never_spans_a_page_and_is_bounded(engine: Engine) -> None:
    """AC-7 / FR-6: the fetch holds at most one batch, whatever the source size."""
    sizes: list[int] = []
    real = PostingSink.write_batch

    def spy(self: PostingSink, source: str, postings: Any, *, pages: int, total: int) -> None:
        sizes.append(len(postings))
        real(self, source, postings, pages=pages, total=total)

    config = RunConfig(
        description_max_chars=15_000, raw_retention_days=90, fetch_batch_size=40, now=lambda: NOW
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(PostingSink, "write_batch", spy)
        await _run(engine, PagedConnector("big", count=1_000, per_page=250), config=config)
    assert max(sizes) <= 40
    assert sum(sizes) == 1_000
    assert len(sizes) >= 25


async def test_stored_posting_is_pii_stripped_with_retention(engine: Engine) -> None:
    """AC-2 (FR-1): no email reaches storage; retain_until is fetched_at plus retention."""
    connector = PagedConnector(
        "pii", count=1, per_page=1, description="Apply to jane.doe@example.com today."
    )
    await _run(engine, connector)
    with engine.connect() as conn:
        row = conn.execute(select(raw_posting)).mappings().one()
    assert "jane.doe@example.com" not in str(row["payload"])
    assert row["retain_until"] == row["fetched_at"] + timedelta(days=90)
    assert row["run_id"] == "r1"
    assert row["source"] == "pii"


async def test_run_source_ledger_has_one_row_per_source(engine: Engine) -> None:
    """AC-3 (FR-2): ok, failed and skipped sources are each recorded with their counts."""
    from odyssean.domain.errors import SourceUnavailable
    from odyssean.domain.policy import SourceTier

    keyed = FakeConnector("keyed", tier=SourceTier.OPT_IN, requires_credentials=["K_KEY"])
    registry = make_registry(
        FakeConnector("good", count=3),
        FakeConnector("bad", count=0, error=SourceUnavailable("down", source="bad")),
        keyed,
    )
    registry.enable("keyed")
    async with make_http() as http:
        result = await run_pipeline(engine, registry, http, run_id="r1", config=CONFIG)
    rows = {r.source: r for r in load_sources(engine, "r1")}
    assert {s: r.status for s, r in rows.items()} == {
        "good": "ok",
        "bad": "failed",
        "keyed": "skipped",
    }
    assert rows["good"].postings == 3
    assert rows["good"].started_at is not None
    assert rows["good"].finished_at is not None
    assert rows["bad"].error_type == "SourceUnavailable"
    assert {s.source_id: s.status for s in result.sources}["keyed"] is SourceStatus.SKIPPED


async def test_cut_off_fetch_keeps_the_postings_it_yielded(engine: Engine) -> None:
    """A deadline flushes the buffered batch before the source is recorded degraded."""
    import asyncio

    class Slow(PagedConnector):
        async def fetch(self, ctx: Any) -> Any:
            async for posting in super().fetch(ctx):
                yield posting
            await asyncio.sleep(30)

    config = RunConfig(
        description_max_chars=15_000,
        raw_retention_days=90,
        source_deadline_seconds=0.2,
        fetch_batch_size=100,
        now=lambda: NOW,
    )
    result = await _run(engine, Slow("slow", count=5, per_page=5), config=config)
    assert result.sources[0].status is SourceStatus.DEGRADED
    assert _raw_count(engine, "slow") == 5
    with engine.connect() as conn:
        assert conn.execute(select(run_source.c.postings)).scalar_one() == 5


async def test_database_failure_stops_the_run_instead_of_blaming_the_source(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A batch the database refuses fails the run; it is not recorded as the source failing."""

    def refuse(*_: Any, **__: Any) -> None:
        raise PersistenceError("could not store a batch for good: OperationalError")

    monkeypatch.setattr(PostingSink, "write_batch", refuse)
    with pytest.raises(PersistenceError):
        await _run(engine, FakeConnector("good", count=2))
    with engine.connect() as conn:
        assert conn.execute(select(run.c.status)).scalar_one() == RunStatus.FAILED


def test_normalise_stage_reads_the_run_from_the_database(engine: Engine) -> None:
    """AC-4 (FR-3): with no connector and nothing in memory, the stage builds the clean layer."""
    sink = PostingSink(engine, "r1", retention_days=90)
    with engine.begin() as conn:
        conn.execute(run.insert().values(run_id="r1", started_at=NOW, status="running"))
        conn.execute(run_source.insert().values(run_id="r1", source="stored", status="running"))
    postings = [_posting("stored", n) for n in range(3)]
    sink.write_batch("stored", postings, pages=1, total=3)
    with engine.begin() as conn:
        counts = NormaliseStage(CONFIG).run(conn, StageContext("r1", lambda: NOW))
        assert counts["normalised"] == 3
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(job)).scalar_one() == 3


def test_normalise_stage_is_idempotent(engine: Engine) -> None:
    """A resumed run runs the stage again: no duplicate jobs, no duplicate rejects."""
    sink = PostingSink(engine, "r1", retention_days=90)
    with engine.begin() as conn:
        conn.execute(run.insert().values(run_id="r1", started_at=NOW, status="running"))
        conn.execute(run_source.insert().values(run_id="r1", source="s", status="running"))
    bad = RawPosting(source="s", source_job_id="bad", fetched_at=NOW, title="")
    sink.write_batch("s", [_posting("s", 1), bad], pages=1, total=2)
    for _ in range(2):
        with engine.begin() as conn:
            NormaliseStage(CONFIG).run(conn, StageContext("r1", lambda: NOW))
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(job)).scalar_one() == 1
        # one reject row per defect (empty title, missing company, missing URL), not doubled
        assert conn.execute(select(func.count()).select_from(reject)).scalar_one() == 3


def test_buffer_without_a_sink_keeps_postings_for_dry_runs() -> None:
    buffer = PostingBuffer("dry")
    buffer.add(_posting("dry", 1), pages=1)
    buffer.flush(1)  # a no-op
    assert [p.source_job_id for p in buffer.kept] == ["dry-1"]
    assert buffer.total == 1


def test_sink_module_exposes_a_default_batch_size() -> None:
    assert sink_module.DEFAULT_BATCH_SIZE == 100


def _posting(source: str, n: int) -> RawPosting:
    return RawPosting(
        source=source,
        source_job_id=f"{source}-{n}",
        fetched_at=NOW,
        title="Machine Learning Engineer",
        company_name="Acme Ltd",
        location_raw="London",
        source_url=f"https://example.com/{source}/{n}",
        description="Build models.",
    )
