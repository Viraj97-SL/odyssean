"""SPEC-006 FR-11, FR-12: the whiteboard and the short- and medium-term memory layers."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, insert

from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings
from odyssean.memory.store import MEDIUM_TTL, Layer, SqliteMemoryStore
from odyssean.memory.whiteboard import EntryKind, Whiteboard
from odyssean.storage.cv_tables import orch_run

START = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


class _Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    opened = open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))
    with opened.begin() as conn:
        for run_id in ("r1", "r2"):
            conn.execute(
                insert(orch_run).values(run_id=run_id, status="running", goal={}, started_at=START)
            )
    yield opened
    opened.dispose()


def test_whiteboard_entries_are_ordered_and_scoped_to_their_run(engine: Engine) -> None:
    """FR-11 (AC-8): every reader of a run sees the same entries in the order they were posted."""
    board, other = Whiteboard(engine, "r1"), Whiteboard(engine, "r2")
    first = board.post("supervisor", EntryKind.PLAN, {"jobs": ["j1"]})
    other.post("supervisor", EntryKind.PLAN, {"jobs": ["j9"]})
    second = board.post("tier1", EntryKind.EVENT, {"job_id": "j1", "outcome": "failed"})

    entries = board.entries()

    assert [e.seq for e in entries] == [first, second]
    assert [e.kind for e in entries] == [EntryKind.PLAN, EntryKind.EVENT]
    assert entries[1].payload == {"job_id": "j1", "outcome": "failed"}
    assert [e.author for e in board.entries(after=first)] == ["tier1"]
    assert [e.seq for e in board.entries(kind=EntryKind.PLAN)] == [first]
    assert not hasattr(board, "update")
    assert not hasattr(board, "delete")


def test_put_get_overwrite_and_namespaces(engine: Engine) -> None:
    """FR-12: a key holds one value per layer and namespace; a second put replaces it."""
    store = SqliteMemoryStore(engine)
    store.put(Layer.SHORT, "r1", "j1", {"tier": 1})
    store.put(Layer.SHORT, "r1", "j1", {"tier": 2})
    store.put(Layer.SHORT, "r2", "j1", {"tier": 9})
    store.put(Layer.MEDIUM, "r1", "j1", {"tier": 5})

    assert store.get(Layer.SHORT, "r1", "j1") == {"tier": 2}
    assert store.get(Layer.MEDIUM, "r1", "j1") == {"tier": 5}
    assert store.get(Layer.LONG, "r1", "j1") is None
    assert store.items(Layer.SHORT, "r1") == {"j1": {"tier": 2}}


def test_short_memory_is_forgotten_with_its_run_only(engine: Engine) -> None:
    """FR-12: forgetting a run's short-term memory leaves other runs and layers alone."""
    store = SqliteMemoryStore(engine)
    store.put(Layer.SHORT, "r1", "a", {})
    store.put(Layer.SHORT, "r1", "b", {})
    store.put(Layer.SHORT, "r2", "a", {})
    store.put(Layer.MEDIUM, "r1", "a", {})

    assert store.forget(Layer.SHORT, "r1") == 2
    assert store.items(Layer.SHORT, "r1") == {}
    assert store.items(Layer.SHORT, "r2") == {"a": {}}
    assert store.items(Layer.MEDIUM, "r1") == {"a": {}}


def test_medium_memory_expires_and_long_memory_does_not(engine: Engine) -> None:
    """FR-12: medium-term items stop being read after their time; long-term items stay."""
    clock = _Clock()
    store = SqliteMemoryStore(engine, clock=clock)
    store.put(Layer.MEDIUM, "host", "k", {"n": 1})
    store.put(Layer.LONG, "host", "k", {"n": 2})

    clock.now = START + MEDIUM_TTL - timedelta(seconds=1)
    assert store.get(Layer.MEDIUM, "host", "k") == {"n": 1}
    clock.now = START + MEDIUM_TTL + timedelta(seconds=1)

    assert store.get(Layer.MEDIUM, "host", "k") is None
    assert store.items(Layer.MEDIUM, "host") == {}
    assert store.get(Layer.LONG, "host", "k") == {"n": 2}
    assert store.purge_expired() == 1
    assert store.purge_expired() == 0
