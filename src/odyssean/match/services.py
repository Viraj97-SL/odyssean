"""Assemble the optional match stages from settings (FR-17, FR-22, C51).

Nothing is on by default: with `dense_enabled` false no embedder is built, and a model that is
enabled but not installed (or whose extra is missing) leaves its slot empty, which the
orchestrator records as "embedder unavailable" instead of failing the run.
"""

from __future__ import annotations

from odyssean.config.settings import Settings
from odyssean.match.dense import DenseRetriever
from odyssean.match.embedder_registry import build_embedder
from odyssean.match.judge import LLMJudge, ScoreCache
from odyssean.match.rerank import BgeReranker, build_reranker
from odyssean.match.run import MatchServices
from odyssean.match.stages import StageUnavailableError
from odyssean.privacy.llm import GatedLLMClient
from odyssean.storage.embedding_cache import DiskEmbeddingCache

EMBEDDING_CACHE_FILE = "cache/embeddings.sqlite"


def _dense(settings: Settings) -> DenseRetriever | None:
    if not settings.matching.dense_enabled:
        return None
    try:
        cache = DiskEmbeddingCache(settings.data_dir / EMBEDDING_CACHE_FILE)
        return DenseRetriever(build_embedder(settings.matching.embedder, settings), cache)
    except StageUnavailableError:
        return None


def _reranker(settings: Settings) -> BgeReranker | None:
    if settings.matching.reranker == "none":
        return None
    try:
        return build_reranker(settings)
    except StageUnavailableError:
        return None


def _judge(
    settings: Settings, llm: GatedLLMClient | None, cache: ScoreCache | None
) -> LLMJudge | None:
    """The judge only when it is enabled AND a gated client is supplied (FR-20, FR-28)."""
    if not settings.matching.llm_judge_enabled or llm is None:
        return None
    return LLMJudge(llm, cache)


def build_match_services(
    settings: Settings,
    *,
    llm: GatedLLMClient | None = None,
    judge_cache: ScoreCache | None = None,
) -> MatchServices:
    """The stages `settings` asks for and the machine can run.

    `judge_cache` persists judge scores across runs (the CV store); default is in memory.
    """
    return MatchServices(
        dense=_dense(settings),
        reranker=_reranker(settings),
        judge=_judge(settings, llm, judge_cache),
    )
