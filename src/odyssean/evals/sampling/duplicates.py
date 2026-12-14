"""Candidate duplicate pairs for the duplicate labels (SPEC-005 FR-1, L06).

Half the pairs come from one dedup cluster (probable duplicates), half are near-misses: postings
of the same company in different clusters, ranked by word-shingle overlap. The output carries
only ids and description hashes. The cluster id, the rule and the similarity decide which pairs
are drawn but are never written to the output, because the labeller must judge blind. A side
that cannot be filled is reported as a shortfall, never padded.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from typing import Final

from odyssean.config.settings import DedupSettings
from odyssean.dedup.fuzzy import shingles
from odyssean.evals.sampling.sample import rank_key

NEAR_MISS_POOL_FACTOR: Final = 3  # rank by similarity, then draw from the closest 3x as many
MAX_PER_COMPANY: Final = 60  # bounds the pairwise work per company
_PARAMS: Final = DedupSettings()


@dataclass(frozen=True)
class PairRow:
    """A job as the pair sampler reads it. Not shown to the labeller."""

    job_id: str
    cluster_id: str
    source: str
    company_norm: str
    description_text: str
    description_hash: str


@dataclass(frozen=True)
class PairCandidate:
    """One pair to label: ids and hashes only, in an order that says nothing."""

    first_id: str
    second_id: str
    first_hash: str
    second_hash: str


@dataclass(frozen=True)
class PairDraw:
    pairs: list[PairCandidate]
    same_cluster: int
    near_miss: int


def _jaccard(a: set[str], b: set[str]) -> float:
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def _same_cluster_pairs(rows: list[PairRow], seed: int) -> list[tuple[PairRow, PairRow]]:
    clusters: dict[str, list[PairRow]] = defaultdict(list)
    for row in rows:
        clusters[row.cluster_id].append(row)
    pairs: list[tuple[PairRow, PairRow]] = []
    for cluster in sorted(clusters, key=lambda c: rank_key(seed, c)):
        members = sorted(clusters[cluster], key=lambda r: rank_key(seed, r.job_id))
        if len(members) >= 2:
            pairs.append((members[0], members[1]))
    return pairs


def _near_miss_pairs(rows: list[PairRow], seed: int) -> list[tuple[PairRow, PairRow]]:
    by_company: dict[str, list[PairRow]] = defaultdict(list)
    for row in rows:
        by_company[row.company_norm].append(row)
    scored: list[tuple[float, PairRow, PairRow]] = []
    for company in sorted(by_company):
        group = sorted(by_company[company], key=lambda r: rank_key(seed, r.job_id))
        grams = {r.job_id: shingles(company, r.description_text, _PARAMS) for r in group}
        for a, b in combinations(group[:MAX_PER_COMPANY], 2):
            if a.cluster_id != b.cluster_id:
                scored.append((_jaccard(grams[a.job_id], grams[b.job_id]), a, b))
    scored = [item for item in scored if item[0] > 0]
    scored.sort(key=lambda item: (-item[0], rank_key(seed, item[1].job_id + item[2].job_id)))
    return [(a, b) for _, a, b in scored]


def _candidate(pair: tuple[PairRow, PairRow], seed: int) -> PairCandidate:
    first, second = sorted(pair, key=lambda r: rank_key(seed, r.job_id))
    return PairCandidate(
        first.job_id, second.job_id, first.description_hash, second.description_hash
    )


def _take(
    pairs: list[tuple[PairRow, PairRow]], count: int, seed: int, pool_factor: int
) -> list[tuple[PairRow, PairRow]]:
    pool = pairs[: max(count * pool_factor, count)]
    pool = sorted(pool, key=lambda p: rank_key(seed, p[0].job_id + p[1].job_id))
    return pool[:count]


def draw_duplicate_pairs(rows: list[PairRow], *, size: int, seed: int) -> PairDraw:
    """About `size` pairs, half from one cluster and half near-miss, in seeded order."""
    half = size // 2
    same = _take(_same_cluster_pairs(rows, seed), size - half, seed, 1)
    seen = {frozenset((a.job_id, b.job_id)) for a, b in same}
    near_all = [
        p for p in _near_miss_pairs(rows, seed) if frozenset((p[0].job_id, p[1].job_id)) not in seen
    ]
    near = _take(near_all, half, seed, NEAR_MISS_POOL_FACTOR)
    candidates = [_candidate(p, seed) for p in [*same, *near]]
    candidates.sort(key=lambda c: rank_key(seed, c.first_id + c.second_id))
    return PairDraw(candidates, len(same), len(near))
