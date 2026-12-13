"""FR-21, FR-22, FR-7 (AC-21, AC-22), C56: the match orchestrator, with stub stages (no models)."""

import json
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, insert

from odyssean.config.settings import MatchingSettings, Settings
from odyssean.cv.delete import delete_cv
from odyssean.domain.errors import MatchRunAborted
from odyssean.domain.job import Job, Skill
from odyssean.match.bm25 import Bm25MissingError, RetrievalHit
from odyssean.match.filters import HardFilters
from odyssean.match.results import ResultsStore
from odyssean.match.run import MatchRequest, MatchServices, run_match
from odyssean.match.stages import JudgeOutcome
from odyssean.profile.models import RedactedRole, ScoringSkill, ScoringView
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store
from odyssean.storage.cv_tables import cv_file
from odyssean.storage.runs import RunAlreadyActiveError
from odyssean.storage.tables import job, job_enrichment, metadata

NOW = datetime(2026, 12, 13, tzinfo=UTC)
CV = "cv_aaaa"
ESCO = "http://data.europa.eu/esco/skill/"
PYTORCH, SQL, SPARK = ESCO + "pytorch", ESCO + "sql", ESCO + "spark"
CANARIES = ("CANARYSUMMARY", "CANARYDESC", "CanaryCorp")


def _tick() -> float:
    return 0.0


def _clock() -> datetime:
    return NOW


class OverlapRetriever:
    """A stand-in for BM25: counts query words found in the job text."""

    model_id = "overlap-test"

    def __init__(self, on_call: Any = None) -> None:
        self._on_call = on_call

    def retrieve(self, query: str, jobs: Sequence[Job], top_n: int) -> list[RetrievalHit]:
        if self._on_call is not None:
            self._on_call()
        words = set(query.casefold().split())
        scored = [
            (job.job_id, float(len(words & set(job.description_text.casefold().split()))))
            for job in jobs
        ]
        ranked = sorted((s for s in scored if s[1] > 0), key=lambda s: (-s[1], s[0]))[:top_n]
        return [RetrievalHit(job_id, score, rank) for rank, (job_id, score) in enumerate(ranked, 1)]


class StubReranker:
    model_id = "stub-rerank"

    def __init__(self, scores: dict[str, float]) -> None:
        self._scores = scores

    def score(self, cv_text: str, jobs: Sequence[Job]) -> dict[str, float]:
        return {j.job_id: self._scores.get(j.job_id, 0.0) for j in jobs}


class BrokenReranker:
    model_id = "broken"

    def score(self, cv_text: str, jobs: Sequence[Job]) -> dict[str, float]:
        raise RuntimeError("secret CV text in message CANARYSUMMARY")


class StubJudge:
    model_id = "stub-judge"

    def __init__(self, scores: dict[str, float]) -> None:
        self._scores = scores

    def judge(self, view: ScoringView, jobs: Sequence[Job]) -> JudgeOutcome:
        return JudgeOutcome(scores=self._scores, calls=len(jobs), cost_usd=0.01)


def _job_rows(job_id: str, text: str, skills: list[str], **over: Any) -> tuple[Any, Any]:
    clean: dict[str, Any] = {
        "job_id": job_id,
        "source": "fake",
        "source_job_id": job_id,
        "source_url": f"https://example.org/{job_id}",
        "title": f"Engineer {job_id}",
        "company_name": "Acme",
        "company_norm": "acme",
        "location_raw": "London",
        "city": "London",
        "employment_type": "full_time",
        "description_text": text,
        "truncated": False,
        "description_hash": "h" + job_id,
        "first_seen_at": NOW,
        "last_seen_at": NOW,
        "closed_at": None,
        "dedup_cluster_id": job_id,
        "is_canonical": True,
        "pii_stripped": True,
        "schema_version": 1,
    }
    enrich: dict[str, Any] = {
        "job_id": job_id,
        "role_family": "ml_engineer",
        "seniority": "mid",
        "work_model": "hybrid",
        "salary_source": "structured",
        "salary_annual_gbp_min": Decimal(60000),
        "salary_annual_gbp_max": Decimal(70000),
        "skills": [{"label": s, "alias": None, "esco_uri": ESCO + s.lower()} for s in skills],
        "is_agency": False,
        "enrichment_version": "rules-1",
        "provenance": {},
    }
    clean.update(over)
    return clean, enrich


@pytest.fixture
def jobs_engine(db_engine: Engine) -> Engine:
    metadata.create_all(db_engine)
    rows = [
        _job_rows("j1", "pytorch models and sql pipelines", ["PyTorch", "SQL"]),
        _job_rows("j2", "pytorch models and spark jobs", ["PyTorch", "Spark"]),
        _job_rows("j3", "pytorch models and sql pipelines", ["PyTorch", "SQL"]),  # ties j1
        _job_rows("j4", "pastry chef wanted", [], title="Pastry chef"),
        _job_rows("j5", "pytorch research", ["PyTorch"], closed_at=NOW),  # closed: not a candidate
    ]
    with db_engine.begin() as conn:
        for clean, enrich in rows:
            conn.execute(insert(job).values(**clean))
            conn.execute(insert(job_enrichment).values(**enrich))
    return db_engine


@pytest.fixture
def cv_store(tmp_path: Path) -> Iterator[tuple[Engine, Settings]]:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_cv_store(settings)
    migrate_cv_store(engine, settings)
    with engine.begin() as conn:
        conn.execute(
            insert(cv_file).values(
                cv_id=CV,
                content_hash="h1",
                extension=".pdf",
                size_bytes=1,
                page_count=1,
                stored_path="x",
                created_at=NOW,
            )
        )
    yield engine, settings
    engine.dispose()


def _view() -> ScoringView:
    return ScoringView(
        summary="CANARYSUMMARY pytorch models and sql",
        roles=[
            RedactedRole(
                employer="CanaryCorp",
                title="ML engineer",
                start="2020-01",
                description="CANARYDESC pytorch models",
            )
        ],
        skills=[
            ScoringSkill(
                skill=Skill(label=label, esco_uri=ESCO + label.lower()),
                method="alias",
                confidence=1.0,
                strength="listed",
            )
            for label in ("PyTorch", "SQL")
        ],
    )


def _request(run_id: str, **over: Any) -> MatchRequest:
    base: dict[str, Any] = {
        "cv_id": CV,
        "view": _view(),
        "filters": HardFilters(),
        "run_id": run_id,
    }
    return MatchRequest(**{**base, **over})


def _run(
    jobs_engine: Engine,
    cv_store: tuple[Engine, Settings],
    run_id: str,
    services: MatchServices | None = None,
    settings: MatchingSettings | None = None,
    **over: Any,
) -> Any:
    return run_match(
        _request(run_id, **over),
        job_engine=jobs_engine,
        cv_engine=cv_store[0],
        settings=settings or MatchingSettings(),
        services=services or MatchServices(retriever=OverlapRetriever()),
        clock=_clock,
        timer=_tick,
    )


def _dump(outcome: Any) -> str:
    return json.dumps([m.model_dump() for m in outcome.matches], sort_keys=True)


def test_two_runs_byte_identical_and_no_cv_canaries(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    """AC-21: identical inputs give identical orderings and manifests, and no CV text leaks."""
    first = _run(jobs_engine, cv_store, "r1")
    second = _run(jobs_engine, cv_store, "r2")
    assert _dump(first) == _dump(second)
    assert first.manifest == second.manifest
    # j1 and j3 tie on every score: the lower job_id comes first (FR-21).
    assert [m.job_id for m in first.matches][:2] == ["j1", "j3"]
    assert "j5" not in {m.job_id for m in first.matches}  # closed job
    manifest = json.dumps(first.manifest)
    assert not any(canary in manifest for canary in CANARIES)
    for key in (
        "model_ids",
        "config_hash",
        "profile_hash",
        "filters",
        "seed",
        "timings_s",
        "llm",
        "fusion",
        "corpus_snapshot_id",
        "stages",
    ):
        assert key in first.manifest
    stored = ResultsStore(cv_store[0]).manifest("r1")
    assert stored == json.loads(manifest)
    persisted = ResultsStore(cv_store[0]).list_results(CV, run_id="r1")
    assert [m.job_id for m in persisted] == [m.job_id for m in first.matches]


def test_no_models_runs_degraded_on_retrieval_and_coverage(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    """AC-22: without reranker, dense or judge the run completes and says so."""
    out = _run(jobs_engine, cv_store, "r1")
    assert out.status == "degraded"
    stages = {s["stage"]: s for s in out.manifest["stages"]}
    assert stages["rerank"]["status"] == "degraded"
    assert stages["rerank"]["reason"] == "reranker unavailable"
    assert stages["dense"]["reason"] == "embedder unavailable"
    assert stages["judge"]["status"] == "skipped"
    assert stages["retrieval"]["status"] == "ok"
    top = out.matches[0]
    assert top.detail["status"] == "degraded"
    assert "reranker unavailable" in top.detail["degraded_reasons"]
    assert set(top.stage_scores) >= {"bm25", "skill_coverage"}


def test_skill_coverage_orders_results_with_fusion(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    """Coverage separates jobs the first stage ties: j1 (2/2 skills) beats j2 (1/2)."""
    out = _run(jobs_engine, cv_store, "r1")
    order = [m.job_id for m in out.matches]
    assert order.index("j1") < order.index("j2")
    j2 = next(m for m in out.matches if m.job_id == "j2")
    assert j2.stage_scores["skill_coverage"] == pytest.approx(0.5)
    assert out.manifest["fusion"]["weights"]["rerank"] == MatchingSettings().fusion_rerank_weight


def test_reranker_scores_enter_the_fusion_and_model_id_is_recorded(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    services = MatchServices(
        retriever=OverlapRetriever(), reranker=StubReranker({"j2": 1.0, "j1": 0.1, "j3": 0.1})
    )
    out = _run(jobs_engine, cv_store, "r1", services)
    assert out.matches[0].job_id == "j2"
    assert out.matches[0].stage_scores["rerank"] == 1.0
    assert out.manifest["model_ids"]["reranker"] == "stub-rerank"
    stages = {s["stage"]: s["status"] for s in out.manifest["stages"]}
    assert stages["rerank"] == "ok"


def test_judge_orders_the_top_window_and_cost_is_recorded(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    services = MatchServices(
        retriever=OverlapRetriever(), judge=StubJudge({"j2": 0.9, "j1": 0.2, "j3": 5.0})
    )
    out = _run(jobs_engine, cv_store, "r1", services, MatchingSettings(llm_judge_enabled=True))
    by_id = {m.job_id: m for m in out.matches}
    assert by_id["j3"].stage_scores["judge"] == 1.0  # clamped (FR-28)
    assert [m.job_id for m in out.matches][:3] == ["j3", "j2", "j1"]
    assert by_id["j3"].ordered_by == "judge"
    assert out.manifest["llm"] == {"calls": 3, "cost_usd": 0.01}


def test_a_failing_stage_is_isolated_and_reports_the_type_only(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    """NFR-3: a reranker crash degrades the run; the message (which may hold CV text) is dropped."""
    services = MatchServices(retriever=OverlapRetriever(), reranker=BrokenReranker())
    out = _run(jobs_engine, cv_store, "r1", services)
    stage = next(s for s in out.manifest["stages"] if s["stage"] == "rerank")
    assert stage["status"] == "failed"
    assert "CANARYSUMMARY" not in json.dumps(out.manifest)
    assert out.status == "degraded"
    assert out.matches


def test_zero_after_filters_message_and_status(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    """AC-22: an empty candidate set is a result: how many were removed by which filter."""
    out = _run(jobs_engine, cv_store, "r1", filters=HardFilters(locations=("Narnia",)))
    assert out.matches == []
    assert out.message == "no matches after filters (4 removed by location)"
    assert out.manifest["filters"]["excluded"] == {"location": 4}
    assert ResultsStore(cv_store[0]).manifest("r1") is not None


def test_missing_bm25_package_degrades_retrieval(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-22: without bm25s the run still ranks by skill coverage and says retrieval degraded."""

    def _missing() -> Any:
        raise Bm25MissingError("bm25s is not installed")

    monkeypatch.setattr("odyssean.match.bm25._load_bm25s", _missing)
    out = _run(jobs_engine, cv_store, "r1", MatchServices())
    stage = next(s for s in out.manifest["stages"] if s["stage"] == "retrieval")
    assert (stage["status"], stage["reason"]) == ("degraded", "bm25s unavailable")
    assert out.matches[0].job_id == "j1"  # covered skills, ties by job_id


def test_default_retriever_is_bm25(jobs_engine: Engine, cv_store: tuple[Engine, Settings]) -> None:
    pytest.importorskip("bm25s")
    out = _run(jobs_engine, cv_store, "r1", MatchServices())
    assert out.manifest["model_ids"]["retrieval"] == "bm25s"
    assert "j4" not in {m.job_id for m in out.matches}  # no shared term: not retrieved


def test_cv_deleted_mid_run_aborts_cleanly(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    """FR-7, T-40: deleting the CV during retrieval stops the run before any result is stored."""
    engine, settings = cv_store
    services = MatchServices(
        retriever=OverlapRetriever(on_call=lambda: delete_cv(engine, settings, CV))
    )
    with pytest.raises(MatchRunAborted):
        _run(jobs_engine, cv_store, "r1", services)
    assert ResultsStore(engine).list_results(CV, run_id="r1") == []
    assert ResultsStore(engine).manifest("r1") is None


def test_second_active_run_for_the_cv_is_refused_and_stale_one_is_abandoned(
    cv_store: tuple[Engine, Settings],
) -> None:
    """Run lock: one running match per CV; a run past its lease no longer blocks."""
    results = ResultsStore(cv_store[0])
    lease = timedelta(hours=1)
    results.claim_run("r1", CV, NOW, lease)
    with pytest.raises(RunAlreadyActiveError):
        results.claim_run("r2", CV, NOW + timedelta(minutes=5), lease)
    results.claim_run("r3", CV, NOW + timedelta(hours=2), lease)  # r1 expired: abandoned
    assert results.run_status("r1") == "abandoned"
    assert results.run_status("r3") == "running"


def test_config_hash_follows_the_configuration(
    jobs_engine: Engine, cv_store: tuple[Engine, Settings]
) -> None:
    base = _run(jobs_engine, cv_store, "r1")
    other = _run(jobs_engine, cv_store, "r2", settings=MatchingSettings(fusion_coverage_weight=0.9))
    assert base.manifest["config_hash"] != other.manifest["config_hash"]
    assert base.manifest["profile_hash"] == other.manifest["profile_hash"]
