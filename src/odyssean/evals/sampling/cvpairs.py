"""CV-job pairs for the relevance labels (SPEC-005 FR-2, L07).

For each synthetic persona, about half the pairs are depth-pooled (the top `depth` of each
retrieval arm, drawn in seeded order) and half are drawn uniformly from the rest of the open
jobs, so grade-0 items exist. Pooled arms are offline and need no torch: BM25, skill coverage and
their reciprocal-rank fusion. `draw_cv_pairs` is pure over ranked id lists; `rank_arms` builds
them. The arms the pool used are recorded in the draw, never per pair: a pair carries only the
persona, the job id and the description hash, in a seeded shuffled order.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from odyssean.domain.job import Job
from odyssean.evals.sampling.sample import rank_key
from odyssean.match.bm25 import Bm25MissingError, RetrievalHit, build_job_index
from odyssean.match.coverage import CoverageWeights, coverage_score
from odyssean.match.hybrid import fuse_hybrid
from odyssean.metrics.personas import PersonaSpec

POOL_DEPTH: Final = 10
RANK_WINDOW: Final = 200
ARM_BM25: Final = "bm25"
ARM_SKILLS: Final = "skill_coverage"
ARM_HYBRID: Final = "hybrid_rrf"


@dataclass(frozen=True)
class CvPair:
    """One CV-job pair to grade: no arm, rank or score."""

    persona_id: str
    job_id: str
    description_hash: str


@dataclass(frozen=True)
class CvPairDraw:
    pairs: list[CvPair]
    pooled: int
    uniform: int
    arms: tuple[str, ...]  # the arms whose top results formed the pool


def _ordered(ids: set[str], seed: int, persona_id: str) -> list[str]:
    return sorted(ids, key=lambda job_id: rank_key(seed, f"{persona_id}:{job_id}"))


def draw_cv_pairs(
    persona_id: str,
    rankings: Mapping[str, Sequence[str]],
    open_ids: Sequence[str],
    hashes: Mapping[str, str],
    size: int,
    seed: int,
    depth: int = POOL_DEPTH,
) -> CvPairDraw:
    """About `size` pairs: half pooled from the arms' top `depth`, the rest uniform."""
    open_set = set(open_ids)
    pool = {j for ranking in rankings.values() for j in ranking[:depth]} & open_set
    pooled = _ordered(pool, seed, persona_id)[: size - size // 2]
    # When the pool is short, uniform draws make up the count; they exclude the pool entirely.
    uniform = _ordered(open_set - pool, seed, persona_id)[: size - len(pooled)]
    chosen = _ordered({*pooled, *uniform}, seed, f"{persona_id}:shuffle")
    pairs = [CvPair(persona_id, job_id, hashes[job_id]) for job_id in chosen]
    return CvPairDraw(pairs, len(pooled), len(uniform), tuple(sorted(rankings)))


def draw_for_personas(
    rankings_by_persona: Mapping[str, Mapping[str, Sequence[str]]],
    open_ids: Sequence[str],
    hashes: Mapping[str, str],
    size: int,
    seed: int,
) -> dict[str, CvPairDraw]:
    """One draw per persona, in persona order."""
    return {
        persona_id: draw_cv_pairs(persona_id, rankings, open_ids, hashes, size, seed)
        for persona_id, rankings in sorted(rankings_by_persona.items())
    }


def persona_query(persona: PersonaSpec) -> str:
    """The text a lexical arm searches with: summary, role titles and skills of the persona."""
    titles = ", ".join(role.title for role in persona.roles)
    return "\n".join([persona.summary, titles, "Skills: " + ", ".join(persona.skills)])


def _label_keys(labels: Sequence[str]) -> frozenset[str]:
    return frozenset(f"label:{label.strip().casefold()}" for label in labels)


def _skill_hits(persona: PersonaSpec, jobs: Sequence[Job]) -> list[RetrievalHit]:
    have = _label_keys(persona.skills)
    weights = CoverageWeights()
    scored = [
        (
            coverage_score(
                essential=_label_keys([s.label for s in job.skills]),
                optional=(),
                have=have,
                weights=weights,
            ).score,
            job.job_id,
        )
        for job in jobs
    ]
    ranked = sorted((item for item in scored if item[0] > 0), key=lambda i: (-i[0], i[1]))
    return [RetrievalHit(job_id, score, rank) for rank, (score, job_id) in enumerate(ranked, 1)]


def rank_arms(persona: PersonaSpec, jobs: Sequence[Job]) -> dict[str, list[str]]:
    """Ranked job ids per offline arm. An arm that cannot run (BM25 without its extra) is left
    out and so never appears in `CvPairDraw.arms`."""
    skills = _skill_hits(persona, jobs)
    arms: dict[str, list[str]] = {ARM_SKILLS: [h.job_id for h in skills]}
    try:
        lexical = build_job_index(jobs).search(persona_query(persona), RANK_WINDOW)
    except Bm25MissingError:
        return arms
    arms[ARM_BM25] = [h.job_id for h in lexical]
    arms[ARM_HYBRID] = [h.job_id for h in fuse_hybrid(lexical, skills, RANK_WINDOW)]
    return arms
