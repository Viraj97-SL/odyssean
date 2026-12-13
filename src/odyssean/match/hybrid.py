"""Hybrid retrieval: fuse BM25 and dense rankings by reciprocal rank fusion (FR-16, C51).

Each retriever returns its best `retrieve_n` (200) jobs; the fusion keeps the best `rerank_m`
(50). A job found by one retriever only still enters the fusion with that retriever's
contribution, so lexical-only and semantic-only hits survive. Scores are rounded before
comparing and ties break by ascending `job_id`, so the order never depends on input order.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Final

from odyssean.match.bm25 import RetrievalHit

RRF_K: Final = 60
SCORE_DECIMALS: Final = 12


def reciprocal_rank_fusion(*rankings: Sequence[RetrievalHit]) -> list[RetrievalHit]:
    """Fuse ranked lists by reciprocal rank; ties by ascending `job_id`."""
    totals: dict[str, float] = {}
    for hits in rankings:
        for hit in hits:
            totals[hit.job_id] = totals.get(hit.job_id, 0.0) + 1.0 / (RRF_K + hit.rank)
    ordered = sorted(totals.items(), key=lambda item: (-round(item[1], SCORE_DECIMALS), item[0]))
    return [RetrievalHit(job_id, score, rank) for rank, (job_id, score) in enumerate(ordered, 1)]


def fuse_hybrid(
    lexical: Sequence[RetrievalHit], dense: Sequence[RetrievalHit], top_m: int
) -> list[RetrievalHit]:
    """The best `top_m` jobs of both retrievers; one retriever alone passes through unchanged."""
    if lexical and dense:
        return reciprocal_rank_fusion(lexical, dense)[:top_m]
    return list(lexical or dense)[:top_m]


def recall_at_k(ranked_ids: Sequence[str], relevant: Collection[str], k: int) -> float:
    """Share of the `relevant` ids found in the first `k` of `ranked_ids` (0.0 if none relevant)."""
    if not relevant:
        return 0.0
    found = set(ranked_ids[:k]) & set(relevant)
    return len(found) / len(set(relevant))
