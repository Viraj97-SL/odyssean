"""Dense first-stage retriever: embed the candidates and search them by cosine (FR-16, C51).

Satisfies the `Retriever` protocol, so the orchestrator treats it like BM25. Job vectors come
through an `EmbeddingCache` (unchanged text is never embedded twice) into a fresh
`ExactCosineIndex` per call, so only the filtered candidates can be returned.
"""

from __future__ import annotations

from collections.abc import Sequence

from odyssean.domain.job import Job
from odyssean.match.bm25 import RetrievalHit
from odyssean.match.embedders import Embedder, EmbeddingCache
from odyssean.match.text import content_hash
from odyssean.match.vector_index import ExactCosineIndex


class DenseRetriever:
    def __init__(self, embedder: Embedder, cache: EmbeddingCache | None = None) -> None:
        self._embedder = embedder
        self._cache = cache or EmbeddingCache()
        self.model_id = embedder.model_id

    def retrieve(self, query: str, jobs: Sequence[Job], top_n: int) -> list[RetrievalHit]:
        if not jobs:
            return []
        texts = [self._embedder.document_text(posting) for posting in jobs]
        vectors = self._cache.embed(self._embedder, texts)
        index = ExactCosineIndex(self._embedder.dimension)
        index.upsert(
            [
                (posting.job_id, content_hash(text), vector)
                for posting, text, vector in zip(jobs, texts, vectors, strict=True)
            ]
        )
        query_vector = self._cache.embed(self._embedder, [self._embedder.query_text(query)])[0]
        return index.search(query_vector, top_n)
