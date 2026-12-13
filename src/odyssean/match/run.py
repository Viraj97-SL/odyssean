"""Match orchestrator (FR-21, FR-22, C56).

Stages, in order: hard filters, first-stage retrieval (BM25, plus dense when configured), rerank,
skill coverage and fusion, optional LLM judge, persist. Every optional stage sits behind a
protocol (`match.stages`); when its implementation is absent or fails the stage records a status
(`match.status`) and the run goes on, so it works with BM25 and skill coverage alone.

Between stages the run calls `ensure_run_active`, so deleting the CV mid-run raises
`MatchRunAborted` and nothing more is written (FR-7, T-40). Ordering is deterministic: ties break
by `job_id`, and the manifest holds hashes, model ids, counts and timings, never CV text.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import Engine

from odyssean.config.settings import MatchingSettings
from odyssean.cv.delete import ensure_run_active
from odyssean.domain.errors import MatchRunAborted
from odyssean.domain.job import Job
from odyssean.match.bm25 import Bm25MissingError, RetrievalHit
from odyssean.match.candidates import corpus_snapshot_id, load_jobs
from odyssean.match.coverage import (
    CoverageWeights,
    SkillCoverage,
    coverage_score,
    fuse_scores,
    fusion_manifest,
    profile_skill_keys,
    requirements_from_job,
)
from odyssean.match.filters import FilterResult, HardFilters, apply_filters
from odyssean.match.hybrid import fuse_hybrid
from odyssean.match.results import ResultsStore, StoredMatch
from odyssean.match.stages import (
    Bm25Retriever,
    Judge,
    JudgeOutcome,
    Reranker,
    Retriever,
    StageUnavailableError,
)
from odyssean.match.status import (
    RunStatus,
    StageReport,
    StageStatus,
    failed,
    ok,
    skipped,
    unavailable,
    zero_after_filters_message,
)
from odyssean.match.text import content_hash, cv_text
from odyssean.profile.models import ScoringView
from odyssean.storage.runs import RunAlreadyActiveError

__all__ = [
    "MatchOutcome",
    "MatchRequest",
    "MatchServices",
    "RunAlreadyActiveError",
    "run_match",
]

MANIFEST_VERSION: Final = 1
SCORE_DECIMALS: Final = 12
TIMING_DECIMALS: Final = 6
NO_HITS_MESSAGE: Final = "no matches: no candidate job shares terms with the CV text"
_MISSING: Final = (Bm25MissingError, StageUnavailableError)
Clock = Callable[[], datetime]
Timer = Callable[[], float]


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class MatchServices:
    """The pluggable stages; `None` means "not available" and is recorded as such."""

    retriever: Retriever | None = None  # default: BM25
    dense: Retriever | None = None
    reranker: Reranker | None = None
    judge: Judge | None = None


@dataclass(frozen=True)
class MatchRequest:
    """One run: the redacted view (never the profile), the filters and where to stop."""

    cv_id: str
    view: ScoringView
    filters: HardFilters
    run_id: str
    top: int | None = None
    seed: int = 0


@dataclass(frozen=True)
class MatchOutcome:
    run_id: str
    status: str
    matches: list[StoredMatch]
    manifest: dict[str, Any]
    message: str | None = None


@dataclass
class _Scored:
    job_id: str
    score: float
    stage_scores: dict[str, float]
    flags: list[str]
    ordered_by: str = "fusion"


def _normalised(scores: dict[str, float]) -> dict[str, float]:
    top = max(scores.values(), default=0.0)
    return {k: (v / top if top > 0 else 0.0) for k, v in scores.items()}


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, float(value)))


def _judge_report(outcome: JudgeOutcome) -> StageReport:
    status = StageStatus.SKIPPED if outcome.status == "skipped" else StageStatus.DEGRADED
    return StageReport(stage="judge", status=status, reason=outcome.reason or "judge not ok")


class _Pipeline:
    def __init__(
        self,
        request: MatchRequest,
        job_engine: Engine,
        cv_engine: Engine,
        settings: MatchingSettings,
        services: MatchServices,
        clock: Clock,
        timer: Timer,
    ) -> None:
        self.request = request
        self.job_engine = job_engine
        self.cv_engine = cv_engine
        self.settings = settings
        self.services = services
        self.clock = clock
        self.timer = timer
        self.results = ResultsStore(cv_engine)
        self.weights = CoverageWeights.from_settings(settings)
        self.status = RunStatus()
        self.timings: dict[str, float] = {}
        self.llm_calls = 0
        self.llm_cost = 0.0
        self.lexical: Retriever = services.retriever or Bm25Retriever()

    # -- helpers -----------------------------------------------------------------------------

    def checkpoint(self) -> None:
        ensure_run_active(self.cv_engine, self.request.run_id)

    def record(self, report: StageReport) -> None:
        self.status = self.status.with_stage(report)

    @contextmanager
    def timed(self, stage: str) -> Iterator[None]:
        started = self.timer()
        try:
            yield
        finally:
            self.timings[stage] = round(self.timer() - started, TIMING_DECIMALS)

    def attempt[T](self, stage: str, component: str, call: Callable[[], T]) -> T | None:
        """Run a stage; a missing or failing implementation is recorded and returns `None`.

        A failure keeps only the exception type, because its message can carry CV text.
        """
        with self.timed(stage):
            try:
                value = call()
            except MatchRunAborted:
                raise
            except _MISSING:
                self.record(unavailable(stage, component))
                return None
            except Exception as exc:  # noqa: BLE001 - stage isolation (NFR-3); recorded below
                self.record(failed(stage, exc))
                return None
        self.record(ok(stage))
        return value

    # -- stages ------------------------------------------------------------------------------

    def candidates(self) -> tuple[FilterResult, list[Job]]:
        with self.timed("filters"), self.job_engine.connect() as conn:
            result = apply_filters(conn, self.request.filters)
            jobs = load_jobs(conn, result.kept_ids)
        self.record(ok("filters"))
        return result, jobs

    def retrieve(self, query: str, jobs: list[Job]) -> tuple[list[RetrievalHit], dict[str, Any]]:
        """Window of at most `rerank_m` hits and the first-stage scores by name."""
        n = self.settings.retrieve_n
        lexical = self.attempt("retrieval", "bm25s", lambda: self.lexical.retrieve(query, jobs, n))
        dense = self._dense(query, jobs)
        signals: dict[str, list[RetrievalHit]] = {}
        if lexical:
            signals["bm25"] = lexical
        if dense:
            signals["dense"] = dense
        if lexical is None and dense is None:  # nothing retrieved: rank every candidate
            ids = [j.job_id for j in jobs][:n]
            return [RetrievalHit(i, 0.0, r) for r, i in enumerate(ids, 1)], {}
        hits = fuse_hybrid(lexical or [], dense or [], self.settings.rerank_m)
        if lexical and dense:
            signals["rrf"] = hits
        return hits, signals

    def _dense(self, query: str, jobs: list[Job]) -> list[RetrievalHit] | None:
        dense = self.services.dense
        if dense is None:
            self.record(unavailable("dense", "embedder"))
            return None
        return self.attempt(
            "dense", "embedder", lambda: dense.retrieve(query, jobs, self.settings.retrieve_n)
        )

    def rerank(self, text: str, window: list[Job]) -> dict[str, float] | None:
        if self.settings.reranker == "none":
            self.record(skipped("rerank", "reranker disabled"))
            return None
        reranker = self.services.reranker
        if reranker is None:
            self.record(unavailable("rerank", "reranker"))
            return None
        scores = self.attempt("rerank", "reranker", lambda: reranker.score(text, window))
        return None if scores is None else {k: _clamp(v) for k, v in scores.items()}

    def score(
        self,
        window: list[Job],
        base: dict[str, float],
        signals: dict[str, Any],
        rerank: dict[str, float] | None,
    ) -> list[_Scored]:
        have = profile_skill_keys(self.request.view)
        scored = []
        for posting in window:
            essential, optional = requirements_from_job(posting)
            cov = coverage_score(
                essential=essential, optional=optional, have=have, weights=self.weights
            )
            first = (
                rerank[posting.job_id]
                if rerank and posting.job_id in rerank
                else base.get(posting.job_id, 0.0)
            )
            scored.append(self._one(posting, first, cov, signals, rerank))
        self.record(ok("coverage"))
        return sorted(scored, key=lambda s: (-round(s.score, SCORE_DECIMALS), s.job_id))

    def _one(
        self,
        posting: Job,
        first: float,
        cov: SkillCoverage,
        signals: dict[str, Any],
        rerank: dict[str, float] | None,
    ) -> _Scored:
        stage_scores = {
            name: hits[posting.job_id] for name, hits in signals.items() if posting.job_id in hits
        }
        if rerank and posting.job_id in rerank:
            stage_scores["rerank"] = rerank[posting.job_id]
        if cov.applicable:
            stage_scores["skill_coverage"] = cov.score
        final = fuse_scores(first, cov, self.weights)
        return _Scored(posting.job_id, final, stage_scores, [])

    def judge(self, scored: list[_Scored], by_id: dict[str, Job]) -> list[_Scored]:
        if not self.settings.llm_judge_enabled:
            self.record(skipped("judge", "judge disabled"))
            return scored
        judge = self.services.judge
        if judge is None:
            self.record(unavailable("judge", "judge"))
            return scored
        head = scored[: self.settings.llm_judge_k]
        jobs = [by_id[s.job_id] for s in head]
        outcome = self.attempt("judge", "judge", lambda: judge.judge(self.request.view, jobs))
        if outcome is None:
            return scored
        self.llm_calls += outcome.calls
        self.llm_cost = round(self.llm_cost + outcome.cost_usd, 6)
        if outcome.status != "ok":
            self.record(_judge_report(outcome))
        if outcome.status != "ok" and not outcome.scores and not outcome.capped:
            return scored  # the judge never ran: nothing to flag
        scores = {k: _clamp(v) for k, v in outcome.scores.items()}
        return self._apply_judge(scores, head, scored, capped=outcome.capped)

    @staticmethod
    def _apply_judge(
        scores: dict[str, float], head: list[_Scored], scored: list[_Scored], *, capped: bool
    ) -> list[_Scored]:
        missing = "unjudged_cost_cap" if capped else "unjudged"
        for item in head:
            if item.job_id in scores:
                item.stage_scores["judge"] = scores[item.job_id]
                item.ordered_by = "judge"
            else:
                item.flags.append(missing)
        judged = sorted(
            (s for s in head if s.job_id in scores),
            key=lambda s: (-scores[s.job_id], -round(s.score, SCORE_DECIMALS), s.job_id),
        )
        return [*judged, *(s for s in head if s.job_id not in scores), *scored[len(head) :]]

    # -- assembly ----------------------------------------------------------------------------

    def manifest(
        self, filters: FilterResult, jobs: list[Job], message: str | None
    ) -> dict[str, Any]:
        req = self.request
        reranker, dense, judge = self.services.reranker, self.services.dense, self.services.judge
        config = {
            "matching": self.settings.model_dump(mode="json"),
            "filters": asdict(req.filters),
            "top": self._top(),
        }
        manifest: dict[str, Any] = {
            "schema_version": MANIFEST_VERSION,
            "status": self.status.result_status.value,
            "model_ids": {
                "retrieval": self.lexical.model_id,
                "dense": dense.model_id if dense else None,
                "reranker": reranker.model_id if reranker else None,
                "judge": judge.model_id if judge else None,
            },
            "config_hash": _hash_json(config),
            "profile_hash": content_hash(req.view.model_dump_json()),
            "corpus_snapshot_id": corpus_snapshot_id(jobs),
            "filters": {
                "applied": list(filters.applied),
                "excluded": filters.excluded,
                "considered": filters.considered,
                "kept": len(filters.kept_ids),
            },
            "fusion": fusion_manifest(self.weights),
            "seed": req.seed,
            "stages": [s.model_dump(mode="json") for s in self.status.stages],
            "timings_s": self.timings,
            "llm": {"calls": self.llm_calls, "cost_usd": self.llm_cost},
        }
        if message:
            manifest["message"] = message
        return manifest

    def _top(self) -> int:
        return self.request.top or self.settings.rerank_m

    def stored(self, scored: list[_Scored], filters: FilterResult) -> list[StoredMatch]:
        reasons = list(self.status.degraded_reasons)
        status = self.status.result_status.value
        return [
            StoredMatch(
                job_id=item.job_id,
                rank=rank,
                score=item.score,
                stage_scores=item.stage_scores,
                ordered_by=item.ordered_by,
                detail={
                    "status": status,
                    "degraded_reasons": reasons,
                    "applied_filters": list(filters.applied),
                    "flags": [*filters.flags.get(item.job_id, ()), *item.flags],
                },
            )
            for rank, item in enumerate(scored[: self._top()], 1)
        ]

    def finish(
        self,
        matches: list[StoredMatch],
        filters: FilterResult,
        jobs: list[Job],
        message: str | None,
    ) -> MatchOutcome:
        manifest = self.manifest(filters, jobs, message)
        self.results.save_results(self.request.run_id, matches)
        self.results.finish_run(self.request.run_id, manifest["status"], manifest, self.clock())
        return MatchOutcome(self.request.run_id, manifest["status"], matches, manifest, message)

    def execute(self) -> MatchOutcome:
        filters, jobs = self.candidates()
        self.checkpoint()
        if not jobs:
            return self.finish([], filters, jobs, zero_after_filters_message(filters.excluded))
        text = cv_text(self.request.view).text
        hits, signals = self.retrieve(text, jobs)
        self.checkpoint()
        if not hits:
            return self.finish([], filters, jobs, NO_HITS_MESSAGE)
        by_id = {j.job_id: j for j in jobs}
        window = [by_id[h.job_id] for h in hits]
        rerank = self.rerank(text, window)
        self.checkpoint()
        first = signals.get("rrf") or signals.get("bm25") or signals.get("dense") or []
        base = _normalised({h.job_id: h.score for h in first})
        scored = self.score(window, base, _by_job(signals), rerank)
        self.checkpoint()
        scored = self.judge(scored, by_id)
        self.checkpoint()
        return self.finish(self.stored(scored, filters), filters, jobs, None)


def _by_job(signals: dict[str, Sequence[RetrievalHit]]) -> dict[str, dict[str, float]]:
    return {name: {h.job_id: h.score for h in hits} for name, hits in signals.items()}


def _hash_json(value: Any) -> str:
    blob = json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def run_match(
    request: MatchRequest,
    *,
    job_engine: Engine,
    cv_engine: Engine,
    settings: MatchingSettings,
    services: MatchServices | None = None,
    clock: Clock = _utc_now,
    timer: Timer = time.perf_counter,
) -> MatchOutcome:
    """Run one match for a CV and persist it; raises `MatchRunAborted` if the CV is deleted."""
    pipeline = _Pipeline(
        request, job_engine, cv_engine, settings, services or MatchServices(), clock, timer
    )
    pipeline.results.claim_run(request.run_id, request.cv_id, clock())
    try:
        return pipeline.execute()
    except MatchRunAborted:
        raise
    except Exception:
        pipeline.results.finish_run(request.run_id, "failed", {"status": "failed"}, clock())
        raise
