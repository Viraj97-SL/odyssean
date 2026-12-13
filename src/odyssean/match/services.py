"""Assemble the optional match stages from settings (FR-17, FR-22, C51).

Nothing is on by default: with `dense_enabled` false no embedder is built, and a model that is
enabled but not installed (or whose extra is missing) leaves its slot empty, which the
orchestrator records as "embedder unavailable" instead of failing the run.
"""

from __future__ import annotations

from odyssean.config.settings import Settings
from odyssean.match.dense import DenseRetriever
from odyssean.match.embedder_registry import build_embedder
from odyssean.match.rerank import BgeReranker, build_reranker
from odyssean.match.run import MatchServices
from odyssean.match.stages import StageUnavailableError


def _dense(settings: Settings) -> DenseRetriever | None:
    if not settings.matching.dense_enabled:
        return None
    try:
        return DenseRetriever(build_embedder(settings.matching.embedder, settings))
    except StageUnavailableError:
        return None


def _reranker(settings: Settings) -> BgeReranker | None:
    if settings.matching.reranker == "none":
        return None
    try:
        return build_reranker(settings)
    except StageUnavailableError:
        return None


def build_match_services(settings: Settings) -> MatchServices:
    """The stages `settings` asks for and the machine can run."""
    return MatchServices(dense=_dense(settings), reranker=_reranker(settings))
