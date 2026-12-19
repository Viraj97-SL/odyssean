"""NFR-3 (T27): the async runner fans out per source, isolates failures and declares hosts."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import Engine, func, select

from odyssean.domain.errors import PolicyViolation, SourceUnavailable, UnknownSource
from odyssean.domain.policy import RateLimit, SourceTier
from odyssean.domain.raw import RawPosting
from odyssean.pipeline.runner import RunConfig, run_pipeline
from odyssean.pipeline.stage import NormaliseStage, SourceStatus
from odyssean.storage.runs import RunStatus
from odyssean.storage.tables import job, metadata, run, source_status

if TYPE_CHECKING:
    from odyssean.connectors.base import FetchContext
from pipeline_fakes import NOW, FakeConnector, good_posting, make_http, make_registry

CONFIG = RunConfig(description_max_chars=15_000, raw_retention_days=90, now=lambda: NOW)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


async def _run(engine: Engine, *connectors: FakeConnector, **kwargs: object) -> object:
    registry = make_registry(*connectors, environ=kwargs.pop("environ", {}))  # type: ignore[arg-type]
    async with make_http() as http:
        return await run_pipeline(
            engine,
            registry,
            http,
            run_id="r1",
            config=kwargs.pop("config", CONFIG),  # type: ignore[arg-type]
            stages=[NormaliseStage(CONFIG)],
            **kwargs,  # type: ignore[arg-type]
        )


async def test_declared_hosts_reach_the_http_client(engine: Engine) -> None:
    """T-25: the runner passes each connector's own allowed_hosts to its constrained client."""
    a = FakeConnector("alpha", hosts=frozenset({"a.example.com"}))
    b = FakeConnector("beta", hosts=frozenset({"b.example.com"}))
    await _run(engine, a, b)
    assert a.seen_hosts == frozenset({"a.example.com"})
    assert b.seen_hosts == frozenset({"b.example.com"})


async def test_connector_without_declared_hosts_is_refused(engine: Engine) -> None:
    """T-25: no declared hosts means no unrestricted client; the source fails, others run."""
    bad = FakeConnector("bad", hosts=None)
    good = FakeConnector("good")
    result = await _run(engine, bad, good)
    statuses = {s.source_id: s for s in result.sources}  # type: ignore[attr-defined]
    assert statuses["bad"].status is SourceStatus.FAILED
    assert statuses["bad"].error_type == "PolicyViolation"
    assert bad.seen_hosts is None
    assert statuses["good"].status is SourceStatus.OK


async def test_undeclared_host_call_fails_only_that_source(engine: Engine) -> None:
    """T-25: a call to a host outside the declaration is refused by the client."""
    rogue = FakeConnector("rogue", url="https://evil.example.org/x")
    good = FakeConnector("good")
    result = await _run(engine, rogue, good)
    statuses = {s.source_id: s.status for s in result.sources}  # type: ignore[attr-defined]
    assert statuses == {"good": SourceStatus.OK, "rogue": SourceStatus.FAILED}


async def test_error_after_postings_is_degraded_and_incomplete(engine: Engine) -> None:
    """NFR-3: a mid-fetch error keeps what was fetched and marks the source incomplete."""
    flaky = FakeConnector("flaky", count=3, error=SourceUnavailable("boom", source="flaky"))
    result = await _run(engine, flaky)
    only = result.sources[0]  # type: ignore[attr-defined]
    assert only.status is SourceStatus.DEGRADED
    assert only.postings == 3
    assert only.complete is False
    assert "SourceUnavailable" in (only.reason or "")


async def test_unexpected_exception_is_isolated_with_type_only(engine: Engine) -> None:
    """NFR-3: an unexpected bug in one connector does not stop the run or leak its message."""
    buggy = FakeConnector("buggy", count=0, error=ValueError("secret=abc123"))
    good = FakeConnector("good")
    result = await _run(engine, buggy, good)
    bad = next(s for s in result.sources if s.source_id == "buggy")  # type: ignore[attr-defined]
    assert bad.status is SourceStatus.FAILED
    assert "abc123" not in (bad.reason or "")
    assert result.status is RunStatus.DEGRADED  # type: ignore[attr-defined]


async def test_incomplete_fetch_is_degraded_with_reason(engine: Engine) -> None:
    """FR-31/NFR-3: an incomplete but error-free fetch is degraded and says why."""
    result = await _run(engine, FakeConnector("part", incomplete="empty board"))
    only = result.sources[0]  # type: ignore[attr-defined]
    assert only.status is SourceStatus.DEGRADED
    assert only.reason == "empty board"


async def test_missing_credentials_is_skipped_with_reason(engine: Engine) -> None:
    """FR-33: a wanted source that lacks credentials is skipped, not failed."""
    keyed = FakeConnector("keyed", tier=SourceTier.OPT_IN, requires_credentials=["KEYED_API_KEY"])
    registry = make_registry(keyed, environ={})
    registry.enable("keyed")
    async with make_http() as http:
        result = await run_pipeline(engine, registry, http, run_id="r1", config=CONFIG)
    only = result.sources[0]
    assert only.status is SourceStatus.SKIPPED
    assert "KEYED_API_KEY" in (only.reason or "")
    assert keyed.seen_hosts is None


async def test_requested_disabled_source_is_refused_before_the_run(engine: Engine) -> None:
    """FR-5: naming a source that is not enabled is a policy refusal; no run is recorded."""
    optin = FakeConnector("optin", tier=SourceTier.OPT_IN)
    registry = make_registry(optin)
    async with make_http() as http:
        with pytest.raises(PolicyViolation, match="disabled"):
            await run_pipeline(
                engine, registry, http, run_id="r1", sources=["optin"], config=CONFIG
            )
        with pytest.raises(UnknownSource):
            await run_pipeline(engine, registry, http, run_id="r1", sources=["nope"], config=CONFIG)
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(run)).scalar_one() == 0


async def test_sources_are_stored_and_status_recorded(engine: Engine) -> None:
    """NFR-3: postings are normalised in one stage transaction; source status persists."""
    await _run(engine, FakeConnector("alpha", count=2), FakeConnector("beta", count=1))
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(job)).scalar_one() == 3
        rows = conn.execute(select(source_status.c.source_id, source_status.c.status)).all()
        row = conn.execute(select(run.c.status)).scalar_one()
    assert sorted(tuple(r) for r in rows) == [("alpha", "ok"), ("beta", "ok")]
    assert row == "ok"


async def test_failed_stage_rolls_back_and_fails_the_run(engine: Engine) -> None:
    """NFR-3: a stage that raises leaves nothing half written and the run failed."""

    class Exploding:
        name = "explode"

        def run(self, conn: object, ctx: object) -> dict[str, int]:
            raise RuntimeError("stage bug")

    registry = make_registry(FakeConnector("alpha"))
    async with make_http() as http:
        result = await run_pipeline(
            engine,
            registry,
            http,
            run_id="r1",
            config=CONFIG,
            stages=[NormaliseStage(CONFIG), Exploding()],
        )
    assert result.status is RunStatus.FAILED
    assert [s.status for s in result.stages] == ["ok", "failed"]
    assert result.stages[1].error_type == "RuntimeError"


async def test_concurrency_is_bounded(engine: Engine) -> None:
    """NFR-3: no more than max_concurrent_sources fetches run at once."""
    import asyncio

    active = peak = 0

    class Slow(FakeConnector):
        async def fetch(self, ctx):  # type: ignore[no-untyped-def]
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1
            return
            yield  # pragma: no cover

    config = RunConfig(
        description_max_chars=15_000,
        raw_retention_days=90,
        max_concurrent_sources=2,
        now=lambda: NOW,
    )
    await _run(engine, *(Slow(f"s{i}") for i in range(5)), config=config)
    assert peak == 2


class StallingConnector(FakeConnector):
    """Yields `count` postings, then waits far longer than any deadline (a stalled source)."""

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        self.seen_hosts = ctx.http.allowed_hosts
        for n in range(self.count):
            yield good_posting(ctx, n)
        await asyncio.sleep(3600)


class SlowPacedConnector(FakeConnector):
    """Makes several requests through a one-request-a-minute pacer: the second waits ~60 s."""

    async def fetch(self, ctx: FetchContext) -> AsyncIterator[RawPosting]:
        self.seen_hosts = ctx.http.allowed_hosts
        for n in range(5):
            await ctx.http.get("https://api.example.com/x")
            yield good_posting(ctx, n)


def _deadline_config(seconds: float | None) -> RunConfig:
    return RunConfig(
        description_max_chars=15_000,
        raw_retention_days=90,
        now=lambda: NOW,
        source_deadline_seconds=seconds,
    )


async def test_stalled_source_hits_its_deadline_and_keeps_its_postings(engine: Engine) -> None:
    """A source that never finishes is cut off at its deadline: degraded, partial data kept."""
    stalled = StallingConnector("stalled", count=2)
    good = FakeConnector("good")
    result = await asyncio.wait_for(
        _run(engine, stalled, good, config=_deadline_config(0.2)), timeout=10
    )
    by_id = {s.source_id: s for s in result.sources}  # type: ignore[attr-defined]
    assert by_id["stalled"].status is SourceStatus.DEGRADED
    assert by_id["stalled"].postings == 2
    assert by_id["stalled"].complete is False
    assert by_id["stalled"].error_type == "SourceDeadlineExceeded"
    assert "deadline" in (by_id["stalled"].reason or "")
    assert by_id["good"].status is SourceStatus.OK
    assert result.status is RunStatus.DEGRADED  # type: ignore[attr-defined]


async def test_stalled_source_without_postings_fails(engine: Engine) -> None:
    result = await asyncio.wait_for(
        _run(engine, StallingConnector("stalled", count=0), config=_deadline_config(0.2)),
        timeout=10,
    )
    assert result.sources[0].status is SourceStatus.FAILED  # type: ignore[attr-defined]
    assert result.status is RunStatus.FAILED  # type: ignore[attr-defined]


async def test_pacer_wait_counts_against_the_deadline(engine: Engine) -> None:
    """The rate limiter's own sleeping is inside the deadline, so slow pacing cannot run away."""
    slow = SlowPacedConnector(
        "slow",
        rate_limit=RateLimit(requests_per_minute=1, burst=1),
        hosts=frozenset({"api.example.com"}),
    )
    result = await asyncio.wait_for(_run(engine, slow, config=_deadline_config(0.3)), timeout=10)
    only = result.sources[0]  # type: ignore[attr-defined]
    assert only.status is SourceStatus.DEGRADED
    assert only.postings == 1
    assert only.error_type == "SourceDeadlineExceeded"


async def test_deadline_can_be_disabled(engine: Engine) -> None:
    result = await _run(engine, FakeConnector("good"), config=_deadline_config(None))
    assert result.sources[0].status is SourceStatus.OK  # type: ignore[attr-defined]


async def test_per_source_deadline_override_beats_the_global_deadline(engine: Engine) -> None:
    """A slow-by-design source gets its own budget; the others keep the global one."""
    slow = SlowPacedConnector(
        "slow",
        rate_limit=RateLimit(requests_per_minute=600, burst=1),
        hosts=frozenset({"api.example.com"}),
    )
    stalled = StallingConnector("stalled", count=1)
    config = RunConfig(
        description_max_chars=15_000,
        raw_retention_days=90,
        now=lambda: NOW,
        source_deadline_seconds=0.3,
        source_deadline_overrides={"slow": 30.0},
    )
    result = await asyncio.wait_for(_run(engine, slow, stalled, config=config), timeout=20)
    by_id = {s.source_id: s for s in result.sources}  # type: ignore[attr-defined]
    assert by_id["slow"].status is SourceStatus.OK
    assert by_id["stalled"].error_type == "SourceDeadlineExceeded"


def test_deadline_for_prefers_the_override_and_zero_means_no_limit() -> None:
    config = RunConfig(
        description_max_chars=1,
        raw_retention_days=1,
        source_deadline_seconds=600.0,
        source_deadline_overrides={"a": 3600.0, "b": 0.0},
    )
    assert config.deadline_for("a") == 3600.0
    assert config.deadline_for("b") is None
    assert config.deadline_for("c") == 600.0
    unlimited = RunConfig(
        description_max_chars=1, raw_retention_days=1, source_deadline_seconds=None
    )
    assert unlimited.deadline_for("a") is None
