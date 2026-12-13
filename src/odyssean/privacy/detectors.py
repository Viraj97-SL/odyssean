"""The `EntityDetector` protocol: anything that finds personal data in text (C32, FR-8)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from odyssean.privacy.spans import PiiSpan


@runtime_checkable
class EntityDetector(Protocol):
    """A local detector. Implementations must not make network calls (NFR-3)."""

    name: str

    def detect(self, text: str) -> list[PiiSpan]: ...
