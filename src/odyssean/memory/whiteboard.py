"""The whiteboard: how the agents of one run talk to each other (SPEC-006 FR-11).

An append-only, ordered log of typed entries per run. Every agent in the run reads the same
entries in the same order; there is no way to change or remove one entry (a whole run goes with
its `orch_run` row). Payloads carry codes, ids and counts, never CV text or a credential.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Engine, insert, select

from odyssean.storage.cv_tables import whiteboard_entry


class EntryKind(StrEnum):
    PLAN = "plan"  # the supervisor's task list
    DELEGATION = "delegation"  # a task handed to a tier
    EVENT = "event"  # what a tier reported
    DECISION = "decision"  # what the analyser decided
    REPORT = "report"  # the supervisor's final report


@dataclass(frozen=True)
class Entry:
    seq: int
    run_id: str
    author: str
    kind: EntryKind
    payload: dict[str, Any]
    at: datetime


class Whiteboard:
    def __init__(
        self,
        engine: Engine,
        run_id: str,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._clock = clock
        self.run_id = run_id

    def post(self, author: str, kind: EntryKind, payload: Mapping[str, Any]) -> int:
        """Append one entry and return its sequence number."""
        with self._engine.begin() as conn:
            result = conn.execute(
                insert(whiteboard_entry).values(
                    run_id=self.run_id,
                    author=author,
                    kind=kind.value,
                    payload=dict(payload),
                    at=self._clock(),
                )
            )
        key = result.inserted_primary_key
        if key is None:
            raise RuntimeError("whiteboard insert returned no sequence number")
        return int(key[0])

    def entries(self, *, after: int = 0, kind: EntryKind | None = None) -> list[Entry]:
        """The run's entries in order, optionally only those after a sequence number."""
        query = select(whiteboard_entry).where(
            whiteboard_entry.c.run_id == self.run_id, whiteboard_entry.c.seq > after
        )
        if kind is not None:
            query = query.where(whiteboard_entry.c.kind == kind.value)
        with self._engine.connect() as conn:
            rows = conn.execute(query.order_by(whiteboard_entry.c.seq)).all()
        return [
            Entry(r.seq, r.run_id, r.author, EntryKind(r.kind), dict(r.payload), r.at) for r in rows
        ]
