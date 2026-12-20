"""Short- and medium-term memory behind one interface (SPEC-006 FR-12, FR-13).

- `short`: one run. The namespace is the run id; the supervisor forgets it when the run ends.
- `medium`: across runs for a bounded time (default 30 days): what was learnt about a site's form,
  recent failures. The namespace is usually a host.
- `long`: durable facts with no expiry. Similarity search over postings is a separate index
  (not built yet); this layer holds plain keyed facts.

`SqliteMemoryStore` needs no extra service. Values are JSON objects and must never hold a
credential or CV text: callers store codes, counts and field names, not content.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Final, Protocol

from sqlalchemy import Engine, delete, insert, select, update

from odyssean.storage.cv_tables import memory_item

MEDIUM_TTL: Final = timedelta(days=30)
Value = Mapping[str, Any]


class Layer(StrEnum):
    SHORT = "short"
    MEDIUM = "medium"
    LONG = "long"


DEFAULT_TTL: Final[Mapping[Layer, timedelta | None]] = {
    Layer.SHORT: None,  # ends with its run, see `forget`
    Layer.MEDIUM: MEDIUM_TTL,
    Layer.LONG: None,
}


class MemoryStore(Protocol):
    """What every back end offers; the same tests run against each (SPEC-006 AC-9)."""

    def put(self, layer: Layer, namespace: str, key: str, value: Value) -> None: ...

    def get(self, layer: Layer, namespace: str, key: str) -> dict[str, Any] | None: ...

    def items(self, layer: Layer, namespace: str) -> dict[str, dict[str, Any]]: ...

    def forget(self, layer: Layer, namespace: str) -> int: ...


class SqliteMemoryStore:
    """The layers in the owner-only CV store."""

    def __init__(
        self, engine: Engine, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._engine = engine
        self._clock = clock

    def _scope(self, layer: Layer, namespace: str) -> Any:
        return (memory_item.c.layer == layer.value) & (memory_item.c.namespace == namespace)

    def put(self, layer: Layer, namespace: str, key: str, value: Value) -> None:
        now = self._clock()
        ttl = DEFAULT_TTL[layer]
        row = {
            "value": dict(value),
            "updated_at": now,
            "expires_at": None if ttl is None else now + ttl,
        }
        where = self._scope(layer, namespace) & (memory_item.c.key == key)
        with self._engine.begin() as conn:
            changed = conn.execute(update(memory_item).where(where).values(**row)).rowcount
            if not changed:
                conn.execute(
                    insert(memory_item).values(
                        layer=layer.value, namespace=namespace, key=key, **row
                    )
                )

    def _live(self, layer: Layer, namespace: str) -> Any:
        now = self._clock()
        fresh = memory_item.c.expires_at.is_(None) | (memory_item.c.expires_at > now)
        return self._scope(layer, namespace) & fresh

    def get(self, layer: Layer, namespace: str, key: str) -> dict[str, Any] | None:
        where = self._live(layer, namespace) & (memory_item.c.key == key)
        with self._engine.connect() as conn:
            value = conn.execute(select(memory_item.c.value).where(where)).scalar_one_or_none()
        return None if value is None else dict(value)

    def items(self, layer: Layer, namespace: str) -> dict[str, dict[str, Any]]:
        query = (
            select(memory_item.c.key, memory_item.c.value)
            .where(self._live(layer, namespace))
            .order_by(memory_item.c.key)
        )
        with self._engine.connect() as conn:
            return {row.key: dict(row.value) for row in conn.execute(query)}

    def forget(self, layer: Layer, namespace: str) -> int:
        with self._engine.begin() as conn:
            return int(
                conn.execute(delete(memory_item).where(self._scope(layer, namespace))).rowcount
            )

    def purge_expired(self) -> int:
        """Delete items past their time; reads already ignore them."""
        now = self._clock()
        with self._engine.begin() as conn:
            gone = conn.execute(delete(memory_item).where(memory_item.c.expires_at <= now))
        return int(gone.rowcount)
