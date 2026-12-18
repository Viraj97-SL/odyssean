"""SPEC-004 FR-13, FR-14, FR-16, FR-17, FR-19: the run timeline, progress, pings and alerts."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from sqlalchemy import Engine, select, text

from odyssean.domain.errors import SourceUnavailable
from odyssean.observability.alerts import Problem
from odyssean.observability.events import RunEventLog
from odyssean.observability.observer import Observability
from odyssean.pipeline.runner import RunConfig, run_pipeline
from odyssean.pipeline.stage import NormaliseStage
from odyssean.storage.runs import RunAlreadyActiveError, run_session
from odyssean.storage.tables import metadata, run, run_event
from pipeline_fakes import NOW, Crash, FakeConnector, PagedConnector, make_http, make_registry

CONFIG = RunConfig(
    description_max_chars=15_000, raw_retention_days=90, fetch_batch_size=100, now=lambda: NOW
)


@pytest.fixture
def engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    return db_engine


class FakePinger:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def start(self, run_id: str) -> None:
        self.calls.append(("start", run_id))

    def success(self, run_id: str, status: str) -> None:
        self.calls.append(("success", status))

    def fail(self, run_id: str, status: str) -> None:
        self.calls.append(("fail", status))


class FakeAlerter:
    def __init__(self) -> None:
        self.alerts: list[tuple[str, str, list[Problem]]] = []

    def alert(self, run_id: str, status: str, problems: Any) -> None:
        self.alerts.append((run_id, status, list(problems)))


async def _run(
    engine: Engine, *connectors: Any, observability: Observability | None = None, **kw: Any
) -> Any:
    async with make_http() as http:
        return await run_pipeline(
            engine,
            make_registry(*connectors),
            http,
            run_id="r1",
            config=CONFIG,
            stages=[NormaliseStage(CONFIG)],
            observability=observability,
            **kw,
        )


def _events(engine: Engine) -> list[tuple[str, str | None, str | None, str | None]]:
    with engine.connect() as conn:
        rows = conn.execute(select(run_event).order_by(run_event.c.id)).mappings()
        return [(r["kind"], r["source"], r["stage"], r["status"]) for r in rows]


async def test_timeline_records_run_source_and_stage_in_order(engine: Engine) -> None:
    """AC-16 (FR-14)."""
    await _run(engine, FakeConnector("alpha", count=2))
    assert _events(engine) == [
        ("run_started", None, None, None),
        ("source_started", "alpha", None, None),
        ("source_finished", "alpha", None, "ok"),
        ("stage_started", None, "normalise", None),
        ("stage_finished", None, "normalise", "ok"),
        ("run_finished", None, None, "ok"),
    ]


async def test_resumed_run_says_so(engine: Engine) -> None:
    with pytest.raises(Crash):
        await _run(engine, PagedConnector("alpha", count=10, per_page=5, crash_after=3))
    await _run(engine, PagedConnector("alpha", count=10, per_page=5), resume=True)
    kinds = [kind for kind, *_ in _events(engine)]
    assert "run_failed" in kinds
    assert "run_resumed" in kinds
    assert kinds[-1] == "run_finished"


async def test_a_run_survives_an_unwritable_event_table(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """AC-16: observability never fails the run."""
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE run_event"))
    with caplog.at_level(logging.WARNING, logger="odyssean.observability"):
        result = await _run(engine, FakeConnector("alpha", count=2))
    assert result.status.value == "ok"
    assert "could not record a run event" in caplog.text


def test_event_messages_are_redacted_and_bounded(engine: Engine) -> None:
    """AC-21: no email or secret reaches the timeline."""
    with engine.begin() as conn:
        conn.execute(run.insert().values(run_id="r1", started_at=NOW, status="running"))
    RunEventLog(engine, "r1", lambda: NOW).emit(
        "source_finished", message="mail jane@example.com token=abc123def456 " + "x" * 1000
    )
    with engine.connect() as conn:
        message = conn.execute(select(run_event.c.message)).scalar_one()
    assert "jane@example.com" not in message
    assert "abc123def456" not in message
    assert len(message) <= 300


def test_aq_keys_are_redacted_from_event_messages(engine: Engine) -> None:
    """AC-21: Google's newer AQ. key format never reaches the timeline."""
    key = "AQ." + "x" * 20 + "-_" + "Y" * 28
    with engine.begin() as conn:
        conn.execute(run.insert().values(run_id="r1", started_at=NOW, status="running"))
    RunEventLog(engine, "r1", lambda: NOW).emit("source_finished", message=f"auth failed: {key}")
    with engine.connect() as conn:
        message = conn.execute(select(run_event.c.message)).scalar_one()
    assert key not in message
    assert "x" * 20 not in message


async def test_progress_is_logged_at_every_page(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """AC-14 (FR-13): source, page, cumulative postings and elapsed seconds, per batch."""
    with caplog.at_level(logging.INFO, logger="odyssean.pipeline"):
        await _run(engine, PagedConnector("paged", count=250, per_page=100))
    progress = [r for r in caplog.records if r.getMessage() == "source progress"]
    assert [(r.page, r.postings) for r in progress] == [(1, 100), (2, 200), (3, 250)]  # type: ignore[attr-defined]
    assert all(r.source == "paged" for r in progress)  # type: ignore[attr-defined]
    assert all(hasattr(r, "elapsed_seconds") for r in progress)


async def test_a_good_run_pings_start_and_success_and_sends_no_alert(engine: Engine) -> None:
    """AC-18, AC-19."""
    pinger, alerter = FakePinger(), FakeAlerter()
    obs = Observability(pinger=pinger, alerter=alerter)  # type: ignore[arg-type]
    await _run(engine, FakeConnector("alpha", count=2), observability=obs)
    assert pinger.calls == [("start", "r1"), ("success", "ok")]
    assert alerter.alerts == []


async def test_a_degraded_run_pings_fail_and_alerts_with_error_types(engine: Engine) -> None:
    pinger, alerter = FakePinger(), FakeAlerter()
    obs = Observability(pinger=pinger, alerter=alerter)  # type: ignore[arg-type]
    bad = FakeConnector(
        "bad", count=0, error=SourceUnavailable("https://x.test?k=secret", source="bad")
    )
    await _run(engine, FakeConnector("alpha", count=2), bad, observability=obs)
    assert pinger.calls == [("start", "r1"), ("fail", "degraded")]
    [(run_id, status, problems)] = alerter.alerts
    assert (run_id, status) == ("r1", "degraded")
    assert problems == [Problem("source", "bad", "failed", "SourceUnavailable")]


async def test_a_crashed_run_pings_fail_and_alerts(engine: Engine) -> None:
    pinger, alerter = FakePinger(), FakeAlerter()
    obs = Observability(pinger=pinger, alerter=alerter)  # type: ignore[arg-type]
    with pytest.raises(Crash):
        await _run(
            engine, PagedConnector("alpha", count=10, per_page=5, crash_after=3), observability=obs
        )
    assert pinger.calls[-1] == ("fail", "failed")
    assert alerter.alerts[0][1] == "failed"
    assert alerter.alerts[0][2][0].error_type == "Crash"


async def test_a_refused_second_run_is_not_a_failure_to_report(engine: Engine) -> None:
    """Nothing of the refused run started: no event, no ping, no alert."""
    pinger, alerter = FakePinger(), FakeAlerter()
    obs = Observability(pinger=pinger, alerter=alerter)  # type: ignore[arg-type]
    with run_session(engine, run_id="other"), pytest.raises(RunAlreadyActiveError):
        await _run(engine, FakeConnector("alpha", count=1), observability=obs)
    assert pinger.calls == []
    assert alerter.alerts == []
    assert _events(engine) == []


async def test_error_text_never_reaches_events_alerts_or_logs(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """AC-21 (FR-19): a connector error that carries a secret and an email goes nowhere."""
    alerter = FakeAlerter()
    buggy = FakeConnector("buggy", count=0, error=ValueError("token=abc123def456 jane@example.com"))
    with caplog.at_level(logging.DEBUG):
        await _run(engine, buggy, observability=Observability(alerter=alerter))  # type: ignore[arg-type]
    blob = " ".join([str(_events(engine)), str(alerter.alerts), caplog.text])
    with engine.connect() as conn:
        blob += str(conn.execute(select(run_event.c.message, run_event.c.data)).all())
    assert "abc123def456" not in blob
    assert "jane@example.com" not in blob
    assert "ValueError" in blob
