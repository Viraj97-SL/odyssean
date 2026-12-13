"""Vector index protocol and an in-process exact cosine search (FR-16, C50).

`ExactCosineIndex` keeps every vector in memory and scores a query against all of them with
numpy, so the answer is exact (no approximation) and deterministic: scores are rounded before
comparing, which stops float noise from reordering equal vectors, and ties break by ascending
`job_id`. Entries are upserted by content hash, so an unchanged posting is not re-stored.
pgvector and sqlite-vec adapters wait for the EXP-004 verdict (assumption 10).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, Protocol

import numpy as np
from numpy.typing import NDArray

from odyssean.match.bm25 import RetrievalHit

SCORE_DECIMALS: Final = 9

Vector = Sequence[float]


class VectorIndex(Protocol):
    """Nearest-neighbour search over job vectors by cosine similarity."""

    def upsert(self, items: Sequence[tuple[str, str, Vector]]) -> int:
        """Store `(job_id, content_hash, vector)`; returns how many entries changed."""
        ...

    def remove(self, job_ids: Sequence[str]) -> None: ...

    def search(self, query: Vector, top_n: int) -> list[RetrievalHit]:
        """The best `top_n` entries, best first, ties by ascending `job_id`."""
        ...

    def __len__(self) -> int: ...


class ExactCosineIndex:
    """Brute-force cosine search; fine for the filtered candidate set (thousands of jobs)."""

    def __init__(self, dimension: int) -> None:
        if dimension <= 0:
            raise ValueError("dimension must be positive")
        self._dimension = dimension
        self._hashes: dict[str, str] = {}
        self._unit: dict[str, NDArray[np.float64]] = {}

    def __len__(self) -> int:
        return len(self._hashes)

    def _normalised(self, vector: Vector) -> NDArray[np.float64]:
        array = np.asarray(vector, dtype=np.float64)
        if array.shape != (self._dimension,):
            raise ValueError(f"vector dimension {array.size} differs from {self._dimension}")
        norm = float(np.linalg.norm(array))
        return array / norm if norm > 0 else array

    def upsert(self, items: Sequence[tuple[str, str, Vector]]) -> int:
        changed = 0
        for job_id, content_hash, vector in items:
            if self._hashes.get(job_id) == content_hash:
                continue
            self._unit[job_id] = self._normalised(vector)
            self._hashes[job_id] = content_hash
            changed += 1
        return changed

    def remove(self, job_ids: Sequence[str]) -> None:
        for job_id in job_ids:
            self._hashes.pop(job_id, None)
            self._unit.pop(job_id, None)

    def search(self, query: Vector, top_n: int) -> list[RetrievalHit]:
        unit_query = self._normalised(query)
        if top_n <= 0 or not self._unit:
            return []
        ids = sorted(self._unit)
        scores = np.stack([self._unit[i] for i in ids]) @ unit_query
        ranked = sorted(
            (
                (-round(float(s), SCORE_DECIMALS), i, float(s))
                for i, s in zip(ids, scores, strict=True)
            ),
            key=lambda item: (item[0], item[1]),
        )[:top_n]
        return [RetrievalHit(i, raw, rank) for rank, (_, i, raw) in enumerate(ranked, 1)]
