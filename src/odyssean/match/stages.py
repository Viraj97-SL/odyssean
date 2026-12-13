"""Protocols for the optional ranking stages and the default BM25 retriever (FR-16, FR-18, FR-20).

The orchestrator depends on these interfaces only, so it runs on BM25 and skill coverage alone
and a missing embedder, reranker or judge is a recorded stage status (FR-22), not an import
error. Implementations (C48 to C52, C55) satisfy the protocols; tests use stubs. Every stage
receives text derived from the redacted `ScoringView` and `Job` models, never the profile.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from odyssean.domain.errors import OdysseanError
from odyssean.domain.job import Job
from odyssean.match.bm25 import RetrievalHit, build_job_index
from odyssean.profile.models import ScoringView

BM25_MODEL_ID: Final = "bm25s"
RRF_K: Final = 60


class StageUnavailableError(OdysseanError):
    """A stage implementation cannot run: its extra or model is missing (FR-22)."""


class Retriever(Protocol):
    """First-stage candidate retrieval: BM25 (lexical) or a dense bi-encoder."""

    model_id: str

    def retrieve(self, query: str, jobs: Sequence[Job], top_n: int) -> list[RetrievalHit]:
        """Best `top_n` jobs for `query`, best first, ties by ascending `job_id`."""
        ...


class Reranker(Protocol):
    """Cross-encoder scoring of the retrieved jobs against the CV text."""

    model_id: str

    def score(self, cv_text: str, jobs: Sequence[Job]) -> dict[str, float]:
        """Relevance per job id, normalised to 0..1."""
        ...


@dataclass(frozen=True)
class JudgeOutcome:
    """Judge scores per job id (0..1, clamped by the caller) with the calls and cost spent."""

    scores: dict[str, float]
    calls: int = 0
    cost_usd: float = 0.0


class Judge(Protocol):
    """Optional LLM judge over the top window; sees only the redacted view (FR-20, FR-28)."""

    model_id: str

    def judge(self, view: ScoringView, jobs: Sequence[Job]) -> JudgeOutcome: ...


class Bm25Retriever:
    """The default lexical retriever; raises `Bm25MissingError` without the `ml` extra."""

    model_id = BM25_MODEL_ID

    def retrieve(self, query: str, jobs: Sequence[Job], top_n: int) -> list[RetrievalHit]:
        return build_job_index(jobs).search(query, top_n)


def reciprocal_rank_fusion(*rankings: Sequence[RetrievalHit]) -> list[RetrievalHit]:
    """Fuse ranked lists by reciprocal rank; ties by ascending `job_id`."""
    totals: dict[str, float] = {}
    for hits in rankings:
        for hit in hits:
            totals[hit.job_id] = totals.get(hit.job_id, 0.0) + 1.0 / (RRF_K + hit.rank)
    ordered = sorted(totals.items(), key=lambda item: (-round(item[1], 12), item[0]))
    return [RetrievalHit(job_id, score, rank) for rank, (job_id, score) in enumerate(ordered, 1)]
