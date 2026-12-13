"""FR-16, FR-22 (AC-16, AC-22): hybrid retrieval, RRF, dense retriever and orchestrator wiring."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import test_determinism_manifest as shared
from fake_embedder import FakeEmbedder, make_job
from sqlalchemy import Engine

from odyssean.config.settings import MatchingSettings, Settings
from odyssean.match import stages
from odyssean.match.bm25 import RetrievalHit
from odyssean.match.dense import DenseRetriever
from odyssean.match.hybrid import fuse_hybrid, recall_at_k, reciprocal_rank_fusion
from odyssean.match.run import MatchServices
from odyssean.match.services import build_match_services

# Reuse the orchestrator fixtures (jobs table and CV store) of the determinism tests.
jobs_engine = shared.jobs_engine
cv_store = shared.cv_store
OverlapRetriever = shared.OverlapRetriever
_run = shared._run


def _hits(*ids: str) -> list[RetrievalHit]:
    return [RetrievalHit(job_id, 1.0 / rank, rank) for rank, job_id in enumerate(ids, 1)]


def test_rrf_fusion_recall() -> None:
    """AC-16: each retriever finds one relevant job the other buries; the fusion keeps both."""
    bm25 = _hits("r1", *(f"n{i}" for i in range(60)), "r2")
    dense = _hits("r2", *(f"m{i}" for i in range(60)), "r1")
    relevant = {"r1", "r2"}
    alone = [recall_at_k([h.job_id for h in ranking], relevant, 5) for ranking in (bm25, dense)]
    fused = fuse_hybrid(bm25, dense, top_m=5)
    assert recall_at_k([h.job_id for h in fused], relevant, 5) == 1.0
    assert max(alone) == 0.5
    assert [h.rank for h in fused] == [1, 2, 3, 4, 5]


def test_single_retriever_hits_are_included() -> None:
    fused = fuse_hybrid(_hits("a", "b"), _hits("c"), top_m=10)
    assert {h.job_id for h in fused} == {"a", "b", "c"}


def test_ties_break_by_job_id_whatever_the_input_order() -> None:
    one = reciprocal_rank_fusion(_hits("b"), _hits("a"))
    two = reciprocal_rank_fusion(_hits("a"), _hits("b"))
    assert [h.job_id for h in one] == ["a", "b"] == [h.job_id for h in two]


def test_one_retriever_alone_passes_through_truncated() -> None:
    assert fuse_hybrid(_hits("a", "b", "c"), [], top_m=2) == _hits("a", "b", "c")[:2]
    assert fuse_hybrid([], _hits("x", "y"), top_m=1) == _hits("x")
    assert fuse_hybrid([], [], top_m=3) == []


def test_recall_at_k_edge_cases() -> None:
    assert recall_at_k(["a"], set(), 5) == 0.0
    assert recall_at_k(["a", "b"], {"b"}, 1) == 0.0
    assert recall_at_k(["a", "b"], {"b"}, 2) == 1.0


def test_stages_keeps_importing_the_fusion_from_hybrid() -> None:
    assert stages.reciprocal_rank_fusion is reciprocal_rank_fusion


def test_dense_retriever_ranks_by_similarity_and_caches() -> None:
    embedder = FakeEmbedder()
    dense = DenseRetriever(embedder)
    jobs = [
        make_job("j2", "Pastry chef", "bake bread and cakes"),
        make_job("j1", "ML engineer", "train pytorch models for ranking"),
        make_job("j3", "ML engineer", "train pytorch models for ranking"),
    ]
    hits = dense.retrieve("pytorch ranking models", jobs, 3)
    assert [h.job_id for h in hits] == ["j1", "j3", "j2"]  # tie j1/j3 by job_id
    calls_before = len(embedder.calls)
    assert dense.retrieve("pytorch ranking models", jobs, 2) == hits[:2]
    assert len(embedder.calls) == calls_before  # everything came from the cache
    assert dense.model_id == embedder.model_id


def test_dense_retriever_with_no_jobs_returns_nothing() -> None:
    assert DenseRetriever(FakeEmbedder()).retrieve("anything", [], 5) == []


def test_run_with_embedder_is_no_longer_degraded_for_the_embedder(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    """AC-22: a configured embedder replaces 'embedder unavailable' with a real dense stage."""
    embedder = FakeEmbedder()
    services = MatchServices(retriever=OverlapRetriever(), dense=DenseRetriever(embedder))
    out = _run(jobs_engine, cv_store, "r1", services=services)
    stages_by_name = {s["stage"]: s for s in out.manifest["stages"]}
    assert stages_by_name["dense"]["status"] == "ok"
    reasons = out.matches[0].detail["degraded_reasons"]
    assert "embedder unavailable" not in reasons
    assert out.manifest["model_ids"]["dense"] == embedder.model_id
    assert "dense" in out.matches[0].stage_scores
    assert "rrf" in out.matches[0].stage_scores
    # j4 shares no word with the lexical query, so only the dense retriever returns it
    assert "j4" in {m.job_id for m in out.matches}


def test_runs_with_a_dense_retriever_are_byte_identical(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    def run(run_id: str) -> str:
        services = MatchServices(retriever=OverlapRetriever(), dense=DenseRetriever(FakeEmbedder()))
        out: Any = _run(jobs_engine, cv_store, run_id, services=services)
        return json.dumps([m.model_dump() for m in out.matches], sort_keys=True)

    assert run("r1") == run("r2")


def test_dense_failure_is_recorded_not_raised(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    class _Broken(FakeEmbedder):
        def embed(self, texts: Any) -> Any:
            raise RuntimeError("CANARYSUMMARY leaked")

    services = MatchServices(retriever=OverlapRetriever(), dense=DenseRetriever(_Broken()))
    out = _run(jobs_engine, cv_store, "r1", services=services)
    stage = {s["stage"]: s for s in out.manifest["stages"]}["dense"]
    assert stage["status"] == "failed"
    assert "CANARY" not in json.dumps(out.manifest)
    assert out.matches  # BM25 results still returned


def test_default_settings_build_no_embedder(tmp_path: Path) -> None:
    """Out of the box nothing changes: no dense retriever, no reranker, no model touched."""
    settings = Settings(_env_file=None, data_dir=tmp_path)
    assert settings.matching.dense_enabled is False
    services = build_match_services(settings)
    assert services.dense is None


def test_enabled_but_not_installed_embedder_is_left_to_the_orchestrator(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        matching=MatchingSettings(dense_enabled=True),
    )
    assert build_match_services(settings).dense is None
