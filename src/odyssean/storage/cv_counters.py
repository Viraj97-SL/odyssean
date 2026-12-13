"""Audit counters in the CV store (NFR-4): names and integers only, never CV content."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Engine, insert, select, update

from odyssean.storage.cv_tables import counters


def bump_counter(engine: Engine, name: str, by: int, now: datetime) -> None:
    """Add `by` to the counter `name`, creating it at `by`. A zero increment writes nothing."""
    if by <= 0:
        return
    with engine.begin() as conn:
        current = conn.execute(select(counters.c.value).where(counters.c.name == name)).scalar()
        if current is None:
            conn.execute(insert(counters).values(name=name, value=by, updated_at=now))
        else:
            conn.execute(
                update(counters)
                .where(counters.c.name == name)
                .values(value=current + by, updated_at=now)
            )


def read_counter(engine: Engine, name: str) -> int:
    with engine.connect() as conn:
        value = conn.execute(select(counters.c.value).where(counters.c.name == name)).scalar()
    return int(value or 0)
