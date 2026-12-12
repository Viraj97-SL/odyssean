"""FR-25, AC-25 (A13): explicit state machine, persisted state, legal transitions only."""

from datetime import UTC, datetime
from itertools import pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlalchemy import Engine, create_engine, select, update

from atalanta.apply.flow.machine import (
    RESUMABLE_STATES,
    TERMINAL_STATES,
    TRANSITIONS,
    IllegalTransitionError,
    State,
    StateMachine,
    is_legal,
)
from atalanta.apply.store.migrate import upgrade_apply_store
from atalanta.apply.store.tables import application_events, applications

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
APP = "app-1"


@pytest.fixture(scope="module")
def engine(tmp_path_factory: pytest.TempPathFactory) -> Engine:
    root = tmp_path_factory.mktemp("sm")
    eng = create_engine(f"sqlite:///{(root / 'apply.db').as_posix()}")
    upgrade_apply_store(eng, snapshot_dir=root / "snap")
    with eng.begin() as conn:
        conn.execute(
            applications.insert().values(
                application_id=APP,
                job_id="job-1",
                employer="Northwind Analytics",
                source_channel="greenhouse",
                ats="greenhouse",
                state="planned",
                created_at=NOW,
                updated_at=NOW,
            )
        )
    return eng


def _force(engine: Engine, state: State) -> None:
    with engine.begin() as conn:
        conn.execute(update(applications).values(state=state.value))


def _machine(engine: Engine) -> StateMachine:
    return StateMachine(engine, clock=lambda: NOW)


def test_table_covers_every_state_and_terminals_are_absorbing() -> None:
    assert set(TRANSITIONS) == set(State)
    for state in TERMINAL_STATES:
        assert TRANSITIONS[state] == frozenset()
    assert State.BLOCKED_CAPTCHA not in TERMINAL_STATES  # resumable by the user (8.1)
    assert State.BLOCKED_CAPTCHA in RESUMABLE_STATES
    assert State.SUBMIT_UNCONFIRMED not in TERMINAL_STATES


def test_happy_path_is_legal() -> None:
    path = [
        State.PLANNED,
        State.AWAITING_APPROVAL,
        State.APPROVED,
        State.OPENING,
        State.FILLING,
        State.FILLED_AWAITING_USER,
        State.CONFIRMED,
    ]
    assert all(is_legal(a, b) for a, b in pairwise(path))


def test_nothing_skips_approval_or_reaches_submitted_from_planning() -> None:
    """FR-20/FR-25: no route from plan to opening or filling that bypasses approval."""
    assert not is_legal(State.PLANNED, State.OPENING)
    assert not is_legal(State.PLANNED, State.FILLING)
    assert not is_legal(State.AWAITING_APPROVAL, State.OPENING)
    assert not is_legal(State.APPROVED, State.FILLING)
    assert not is_legal(State.FILLING, State.CONFIRMED)  # confirmation follows the user's click
    assert is_legal(State.APPROVED, State.AWAITING_APPROVAL)  # a later edit forces re-approval


@given(src=st.sampled_from(State), dst=st.sampled_from(State))
@settings(max_examples=200, deadline=None)
def test_only_legal_transitions(engine: Engine, src: State, dst: State) -> None:
    """AC-25 property: a transition succeeds iff the table lists it; otherwise state is intact."""
    _force(engine, src)
    machine = _machine(engine)
    if is_legal(src, dst):
        assert machine.transition(APP, dst) is dst
        assert machine.state_of(APP) is dst
    else:
        with pytest.raises(IllegalTransitionError):
            machine.transition(APP, dst)
        assert machine.state_of(APP) is src


@given(steps=st.lists(st.sampled_from(State), max_size=25))
@settings(max_examples=100, deadline=None)
def test_random_walk_never_leaves_table(engine: Engine, steps: list[State]) -> None:
    """AC-25 property: any attempted sequence leaves only table-legal edges in the event log."""
    _force(engine, State.PLANNED)
    with engine.begin() as conn:
        conn.execute(application_events.delete())
    machine = _machine(engine)
    for target in steps:
        try:
            machine.transition(APP, target)
        except IllegalTransitionError:
            continue
    with engine.connect() as conn:
        rows = conn.execute(
            select(application_events.c.from_state, application_events.c.to_state).where(
                application_events.c.event_type == "transition"
            )
        ).all()
    assert all(State(b) in TRANSITIONS[State(a)] for a, b in rows)


def test_unknown_application_raises(engine: Engine) -> None:
    with pytest.raises(KeyError):
        _machine(engine).state_of("nope")


def test_state_is_persisted_across_machine_instances(engine: Engine) -> None:
    """AC-25: state survives a new process (a new machine over the same store)."""
    _force(engine, State.PLANNED)
    _machine(engine).transition(APP, State.AWAITING_APPROVAL)
    assert _machine(engine).state_of(APP) is State.AWAITING_APPROVAL


def test_concurrent_change_is_detected(engine: Engine) -> None:
    _force(engine, State.PLANNED)
    machine = _machine(engine)
    with pytest.raises(IllegalTransitionError):
        machine.transition(APP, State.AWAITING_APPROVAL, expected=State.APPROVED)
