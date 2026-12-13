"""A deterministic stand-in embedder for tests: hashed bag of words, no model, no network."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from odyssean.domain.job import Job
from odyssean.match.text import job_text

DIMENSION = 32
_WORD = re.compile(r"\w+")


def _slot(word: str) -> int:
    return int.from_bytes(hashlib.sha256(word.encode()).digest()[:4], "big") % DIMENSION


class FakeEmbedder:
    """Counts words into `DIMENSION` hashed slots; texts that share words are similar."""

    model_id = "fake/hashed-bow"
    revision = "test-1"
    dimension = DIMENSION
    licence = "MIT"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def document_text(self, posting: Job) -> str:
        return job_text(posting).text

    def query_text(self, cv_text: str) -> str:
        return cv_text

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        vectors = []
        for text in texts:
            vector = [0.0] * DIMENSION
            for word in _WORD.findall(text.casefold()):
                vector[_slot(word)] += 1.0
            vectors.append(vector)
        return vectors
