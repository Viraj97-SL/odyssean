"""FR-8, AC-8 (A15): one in flight, daily cap, employer cooldown, 1 s pacing, cap-change audit."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from sqlalchemy import Engine, create_engine

from atalanta.apply.audit import AuditLog
from atalanta.apply.caps import (
    CapGuard,
    CapRefusalError,
    HostPacer,
    employer_key,
    record_cap_changes,
)
from atalanta.apply.flow.handwritten import HandWrittenFlow
from atalanta.apply.flow.machine import State
from atalanta.apply.flow.protocol import NewApplication
from atalanta.apply.settings import ApplySettings
from atalanta.apply.store.migrate import upgrade_apply_store

T0 = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    eng = create_engine(f"sqlite:///{(tmp_path / 'apply.db').as_posix()}")
    upgrade_apply_store(eng, snapshot_dir=tmp_path / "snap")
    return eng


def _settings(**kw: object) -> ApplySettings:
    return ApplySettings.model_validate({"daily_cap": 2, "employer_cooldown_days": 7, **kw})


def _plan(flow: HandWrittenFlow, n: int, employer: str) -> str:
    app_id = f"app-{n}"
    flow.start(NewApplication(app_id, f"job-{n}", employer, "greenhouse", "greenhouse"))
    flow.request_approval(app_id)
    flow.approve(app_id, "h" * 64)
    return app_id


def _open(flow: HandWrittenFlow, guard: CapGuard, app_id: str) -> None:
    guard.check_can_open(app_id)
    flow.open_browser(app_id)


def _finish(flow: HandWrittenFlow, app_id: str) -> None:
    flow.begin_fill(app_id)
    flow.finish_fill(app_id)
    flow.conclude(app_id, State.CONFIRMED, "ok")


def test_third_plan_refused_and_pacing_with_time_machine(engine: Engine) -> None:
    """AC-8: the third open in a day is refused (exit 3, naming the cap); pacing holds 1 s."""
    clock = Clock()
    flow = HandWrittenFlow(engine, AuditLog(engine, clock=clock), clock=clock)
    guard = CapGuard(engine, _settings(), clock=clock)
    for n, employer in enumerate(["Alpha Ltd", "Beta Ltd"], start=1):
        app_id = _plan(flow, n, employer)
        _open(flow, guard, app_id)
        _finish(flow, app_id)
        clock.advance(hours=1)
    third = _plan(flow, 3, "Gamma Ltd")
    with pytest.raises(CapRefusalError) as caught:
        guard.check_can_open(third)
    assert caught.value.cap == "daily_cap"
    assert caught.value.exit_code == 3
    assert "daily_cap" in str(caught.value)
    clock.advance(hours=23)  # the first open has left the rolling 24 hours
    guard.check_can_open(third)

    sleeps: list[float] = []
    mono = [100.0]

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        mono[0] += seconds

    pacer = HostPacer(1.0, monotonic=lambda: mono[0], sleep=sleep)
    pacer.wait("boards.greenhouse.io")
    mono[0] += 0.25
    pacer.wait("boards.greenhouse.io")
    pacer.wait("jobs.lever.co")  # a different host is not delayed
    assert sleeps == [pytest.approx(0.75)]


def test_one_in_flight(engine: Engine) -> None:
    clock = Clock()
    flow = HandWrittenFlow(engine, AuditLog(engine, clock=clock), clock=clock)
    guard = CapGuard(engine, _settings(daily_cap=5), clock=clock)
    first = _plan(flow, 1, "Alpha Ltd")
    _open(flow, guard, first)
    second = _plan(flow, 2, "Beta Ltd")
    with pytest.raises(CapRefusalError) as caught:
        guard.check_can_open(second)
    assert caught.value.cap == "in_flight"
    guard.check_can_open(first)  # an application is never blocked by itself


def test_employer_cooldown_uses_employer_key(engine: Engine) -> None:
    clock = Clock()
    flow = HandWrittenFlow(engine, AuditLog(engine, clock=clock), clock=clock)
    guard = CapGuard(engine, _settings(daily_cap=5), clock=clock)
    first = _plan(flow, 1, "Northwind Analytics Ltd.")
    _open(flow, guard, first)
    _finish(flow, first)
    clock.advance(days=1)
    second = _plan(flow, 2, "NORTHWIND analytics limited")
    with pytest.raises(CapRefusalError) as caught:
        guard.check_can_open(second)
    assert caught.value.cap == "employer_cooldown"
    clock.advance(days=7)
    guard.check_can_open(second)


@given(name=st.text(min_size=1, max_size=30))
def test_employer_key_is_case_and_punctuation_insensitive(name: str) -> None:
    assert employer_key(name) == employer_key(name.upper()) == employer_key(f" {name} ")


def test_cap_changes_written_to_audit_at_next_run(engine: Engine) -> None:
    """FR-8: a config change of a cap is logged once, at the next run, with old and new."""
    clock = Clock()
    audit = AuditLog(engine, clock=clock)
    assert record_cap_changes(audit, _settings()) is True  # baseline snapshot
    assert record_cap_changes(audit, _settings()) is False  # unchanged: nothing written
    assert record_cap_changes(audit, _settings(daily_cap=9)) is True
    changes = [r for r in audit.records() if r.event_type == "cap_change"]
    assert len(changes) == 2
    assert changes[-1].payload["meta"]["changed"] == {"daily_cap": [2, 9]}
    assert audit.verify().ok
