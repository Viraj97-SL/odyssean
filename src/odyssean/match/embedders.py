"""Embedder protocol, text recipes and the content-hash embedding cache (FR-17, C48).

An embedder turns job and CV text into vectors. It carries its model id, pinned revision,
dimension and licence so the run manifest can record exactly what produced a ranking. Each
embedder also owns its text recipe (what part of a job or CV it sees), because a title-oriented
model such as JobBERT-v2 needs different input than a sentence model. Nothing here imports a
model package; the adapters in `embedder_adapters` do that lazily.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, Protocol

from odyssean.domain.job import Job
from odyssean.match.text import content_hash

QUERY_TITLE_CHARS: Final = 256


class Embedder(Protocol):
    """A text embedding model. Vectors are plain float lists, so tests need no numpy or torch."""

    model_id: str
    revision: str
    dimension: int
    licence: str

    def document_text(self, posting: Job) -> str:
        """The text of `posting` this model embeds."""
        ...

    def query_text(self, cv_text: str) -> str:
        """The text of the redacted CV this model embeds."""
        ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """One vector of length `dimension` per text, in input order."""
        ...


class EmbeddingCache:
    """Vectors keyed by model id, revision and the text's content hash.

    A text whose hash is unchanged is never embedded twice; changed text is embedded again.
    """

    def __init__(self) -> None:
        self._vectors: dict[tuple[str, str, str], list[float]] = {}

    def embed(self, embedder: Embedder, texts: Sequence[str]) -> list[list[float]]:
        keys = [(embedder.model_id, embedder.revision, content_hash(t)) for t in texts]
        missing: dict[tuple[str, str, str], str] = {}
        for key, text in zip(keys, texts, strict=True):
            if key not in self._vectors and key not in missing:
                missing[key] = text
        if missing:
            fresh = embedder.embed(list(missing.values()))
            for key, vector in zip(missing, fresh, strict=True):
                self._vectors[key] = vector
        return [list(self._vectors[key]) for key in keys]
