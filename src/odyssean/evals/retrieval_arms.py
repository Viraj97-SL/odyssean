"""The six EXP-019 arms over a graded pool (FR-16), built on the shipped match components.

BM25 (`match.bm25`), the embedders and reranker (`match.embedder_registry`, `match.rerank`), RRF
(`match.hybrid`) and the judge prompt (`match.judge`) are reused as they are; this module only
wires them over a `PairQuery`. Models come from `Backends`: the default backends read verified
local model directories and never download, so an arm whose model is not installed raises
`ModelUnavailableError`, which the runner records as a skipped arm with that reason.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Final, Protocol

from pydantic import HttpUrl

from odyssean.config.settings import MatchingSettings, Settings
from odyssean.domain.job import (
    EmploymentType,
    Job,
    RoleFamily,
    SalarySource,
    Seniority,
    WorkModel,
)
from odyssean.evals.pair_set import PairCandidate, PairQuery
from odyssean.llm.protocol import LLMResponse
from odyssean.llm.sync import run_sync
from odyssean.match.bm25 import Bm25Index, RetrievalHit
from odyssean.match.embedder_registry import build_embedder
from odyssean.match.embedders import Embedder
from odyssean.match.hybrid import fuse_hybrid
from odyssean.match.judge import (
    JUDGE_PROMPT_HASH,
    MAX_OUTPUT_TOKENS,
    build_judge_prompt,
    parse_judge_score,
)
from odyssean.match.rerank import build_reranker
from odyssean.match.stages import Reranker, StageUnavailableError
from odyssean.match.text import job_text

ARM_NAMES: Final = (
    "bm25",
    "sbert",
    "jobbert",
    "hybrid",
    "hybrid_rerank",
    "hybrid_rerank_judge",
)
LLM_ARMS: Final = frozenset({"hybrid_rerank_judge"})
HYBRID_DENSE: Final = "sbert"
_INVALID_JUDGE_SCORE: Final = 0.0
_EPOCH: Final = datetime(2026, 1, 1, tzinfo=UTC)


class CompletionClient(Protocol):
    """What the judge arm needs of an LLM client (a `RecordingClient` satisfies it)."""

    @property
    def name(self) -> str: ...

    async def complete(
        self, prompt: str, *, max_output_tokens: int | None = None
    ) -> LLMResponse: ...


class ModelUnavailableError(Exception):
    """A model an arm needs is not pinned and installed locally; the arm is skipped, not run."""


@dataclass(frozen=True)
class QueryRun:
    """One query through one arm: the ranking, best first, and the LLM spend."""

    ranked: list[str]
    llm_cost_usd: float = 0.0
    llm_calls: int = 0


class RetrievalArm(Protocol):
    name: str

    def rank(self, query: PairQuery) -> QueryRun: ...

    def models(self) -> dict[str, str]:
        """Component name -> `model id@revision` of every model the arm used."""
        ...

    def prompt_hashes(self) -> dict[str, str]: ...


EmbedderFactory = Callable[[str], Embedder]
RerankerFactory = Callable[[], Reranker]


@dataclass(frozen=True)
class Backends:
    embedder: EmbedderFactory
    reranker: RerankerFactory
    judge_client: CompletionClient | None = None
    settings: MatchingSettings = field(default_factory=MatchingSettings)


def default_backends(settings: Settings, judge_client: CompletionClient | None = None) -> Backends:
    """Backends over verified local model directories; a missing model is `unavailable`."""

    def embedder(name: str) -> Embedder:
        try:
            return build_embedder(name, settings)
        except (StageUnavailableError, KeyError) as exc:
            raise ModelUnavailableError(f"{name}: {exc}") from exc

    def reranker() -> Reranker:
        try:
            return build_reranker(settings)
        except StageUnavailableError as exc:
            raise ModelUnavailableError(f"reranker: {exc}") from exc

    return Backends(embedder, reranker, judge_client, settings.matching)


def candidate_job(candidate: PairCandidate) -> Job:
    """A `Job` carrying only the fields the match text recipes read."""
    return Job(
        job_id=candidate.job_id,
        source="eval",
        source_job_id=candidate.job_id,
        source_url=HttpUrl(f"https://example.invalid/{candidate.job_id}"),
        title=candidate.title,
        company_name="eval",
        company_norm="eval",
        location_raw="",
        work_model=WorkModel.UNKNOWN,
        employment_type=EmploymentType.UNKNOWN,
        description_text=candidate.text,
        truncated=False,
        description_hash=candidate.job_id,
        salary_source=SalarySource.NONE,
        first_seen_at=_EPOCH,
        last_seen_at=_EPOCH,
        role_family=RoleFamily.OTHER,
        seniority=Seniority.UNKNOWN,
        dedup_cluster_id=candidate.job_id,
        is_canonical=True,
        enrichment_version="eval",
        provenance={},
        pii_stripped=True,
    )


def _jobs(query: PairQuery) -> list[Job]:
    return [candidate_job(c) for c in query.candidates]


def _hits(ids: Sequence[str]) -> list[RetrievalHit]:
    return [RetrievalHit(job_id, 0.0, rank) for rank, job_id in enumerate(ids, 1)]


def _identity(embedder: Embedder) -> str:
    return f"{embedder.model_id}@{embedder.revision}"


class Bm25Arm:
    name = "bm25"

    def rank(self, query: PairQuery) -> QueryRun:
        jobs = _jobs(query)
        index = Bm25Index.build((j.job_id, job_text(j).text) for j in jobs)
        return QueryRun([h.job_id for h in index.search(query.cv_text, len(jobs))])

    def models(self) -> dict[str, str]:
        return {}

    def prompt_hashes(self) -> dict[str, str]:
        return {}


class DenseArm:
    """Cosine similarity of the embedder's query and document vectors; ties by job id."""

    def __init__(self, name: str, embedder: Embedder) -> None:
        self.name = name
        self._embedder = embedder

    def rank(self, query: PairQuery) -> QueryRun:
        jobs = _jobs(query)
        texts = [self._embedder.query_text(query.cv_text)]
        texts += [self._embedder.document_text(j) for j in jobs]
        vectors = self._embedder.embed(texts)
        scored = [
            (_cosine(vectors[0], v), j.job_id) for j, v in zip(jobs, vectors[1:], strict=True)
        ]
        scored.sort(key=lambda pair: (-round(pair[0], 12), pair[1]))
        return QueryRun([job_id for _, job_id in scored])

    def models(self) -> dict[str, str]:
        return {self.name: _identity(self._embedder)}

    def prompt_hashes(self) -> dict[str, str]:
        return {}


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    norm = sum(x * x for x in a) ** 0.5 * sum(y * y for y in b) ** 0.5
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm if norm else 0.0


class HybridArm:
    """BM25 and the dense arm fused by reciprocal rank fusion (k = 60)."""

    name = "hybrid"

    def __init__(self, dense: DenseArm) -> None:
        self._lexical = Bm25Arm()
        self._dense = dense

    def rank(self, query: PairQuery) -> QueryRun:
        lexical = _hits(self._lexical.rank(query).ranked)
        dense = _hits(self._dense.rank(query).ranked)
        return QueryRun([h.job_id for h in fuse_hybrid(lexical, dense, len(query.candidates))])

    def models(self) -> dict[str, str]:
        return self._dense.models()

    def prompt_hashes(self) -> dict[str, str]:
        return {}


class RerankArm:
    """The hybrid list, with its best `rerank_m` re-scored by the cross-encoder."""

    name = "hybrid_rerank"

    def __init__(self, hybrid: HybridArm, reranker: Reranker, rerank_m: int) -> None:
        self._hybrid = hybrid
        self._reranker = reranker
        self._m = rerank_m

    def rank(self, query: PairQuery) -> QueryRun:
        fused = self._hybrid.rank(query).ranked
        by_id = {c.job_id: c for c in query.candidates}
        window, tail = fused[: self._m], fused[self._m :]
        scores = self._reranker.score(query.cv_text, [candidate_job(by_id[i]) for i in window])
        order = {job_id: pos for pos, job_id in enumerate(window)}
        reordered = sorted(window, key=lambda i: (-scores.get(i, 0.0), order[i]))
        return QueryRun(reordered + tail)

    def models(self) -> dict[str, str]:
        return {**self._hybrid.models(), "reranker": self._reranker.model_id}

    def prompt_hashes(self) -> dict[str, str]:
        return {}


class JudgeArm:
    """The reranked list; the top `judge_k` are reordered by the LLM judge's score.

    An answer that is not a valid score counts as the lowest score, so the item sinks within the
    window. Ties keep the reranker order.
    """

    name = "hybrid_rerank_judge"

    def __init__(self, base: RerankArm, client: CompletionClient, judge_k: int) -> None:
        self._base = base
        self._client = client
        self._k = judge_k

    def rank(self, query: PairQuery) -> QueryRun:
        ranked = self._base.rank(query).ranked
        by_id = {c.job_id: c for c in query.candidates}
        window, tail = ranked[: self._k], ranked[self._k :]
        scores: dict[str, float] = {}
        cost = 0.0
        for job_id in window:
            posting = job_text(candidate_job(by_id[job_id])).text
            prompt = build_judge_prompt(query.cv_text, posting)
            response = run_sync(partial(self._complete, prompt))
            cost += response.cost_usd
            parsed = parse_judge_score(response.text)
            scores[job_id] = _INVALID_JUDGE_SCORE if parsed is None else parsed
        order = {job_id: pos for pos, job_id in enumerate(window)}
        reordered = sorted(window, key=lambda i: (-scores[i], order[i]))
        return QueryRun(reordered + tail, llm_cost_usd=round(cost, 6), llm_calls=len(window))

    async def _complete(self, prompt: str) -> LLMResponse:
        return await self._client.complete(prompt, max_output_tokens=MAX_OUTPUT_TOKENS)

    def models(self) -> dict[str, str]:
        return {**self._base.models(), "judge": f"{self._client.name}"}

    def prompt_hashes(self) -> dict[str, str]:
        return {"judge": JUDGE_PROMPT_HASH}


def build_arm(name: str, backends: Backends) -> RetrievalArm:
    """The arm `name`; raises `ModelUnavailableError` or `KeyError` for an unknown name."""
    if name not in ARM_NAMES:
        raise KeyError(f"unknown arm {name!r}; known: {', '.join(ARM_NAMES)}")
    if name == "bm25":
        return Bm25Arm()
    if name in ("sbert", "jobbert"):
        return DenseArm(name, backends.embedder(name))
    hybrid = HybridArm(DenseArm(HYBRID_DENSE, backends.embedder(HYBRID_DENSE)))
    if name == "hybrid":
        return hybrid
    rerank = RerankArm(hybrid, backends.reranker(), backends.settings.rerank_m)
    if name == "hybrid_rerank":
        return rerank
    if backends.judge_client is None:
        raise ModelUnavailableError("judge: no LLM client configured (replay or live guard)")
    return JudgeArm(rerank, backends.judge_client, backends.settings.llm_judge_k)
