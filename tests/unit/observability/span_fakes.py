"""A tracer double that records spans without any opentelemetry module."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any


@dataclass
class FakeSpan:
    name: str
    parent: FakeSpan | None
    attributes: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value


class FakeTracer:
    """Implements the `Tracer` protocol; nested `span` calls get the enclosing span as parent."""

    def __init__(self) -> None:
        self.spans: list[FakeSpan] = []
        self._stack: list[FakeSpan] = []

    @contextmanager
    def span(self, name: str, attributes: Mapping[str, Any] | None = None) -> Iterator[FakeSpan]:
        span = FakeSpan(name, self._stack[-1] if self._stack else None, dict(attributes or {}))
        self.spans.append(span)
        self._stack.append(span)
        try:
            yield span
        except BaseException as exc:
            span.error = type(exc).__name__
            raise
        finally:
            self._stack.pop()

    def shutdown(self) -> None:
        return None

    def named(self, prefix: str) -> list[FakeSpan]:
        return [s for s in self.spans if s.name.startswith(prefix)]
