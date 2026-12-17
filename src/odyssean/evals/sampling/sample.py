"""Seeded, stratified selection of postings to label (SPEC-005 FR-1, L04).

Pure: no database, no clock, no `random` module. Order inside a stratum comes from a SHA-256 of
`seed:job_id`, so a sample is the same on every platform and Python version. Postings are drawn
first so that every non-empty role-family stratum reaches its floor (hard cases such as `other`
are over-sampled); the rest of the quota is spread by source, then round-robin over role family
and seniority inside each source.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Sequence
from dataclasses import dataclass
from typing import Final

ROLE_FLOOR: Final = 10  # per non-empty role-family stratum (FR-1)


@dataclass(frozen=True)
class Candidate:
    """What the sampler may stratify on. These values are never shown to the labeller."""

    job_id: str
    source: str
    role_family: str
    seniority: str
    description_hash: str


def corpus_id(job_ids: Iterable[str]) -> str:
    """Hash of the sorted eligible job ids: the same corpus gives the same id, any change not."""
    digest = hashlib.sha256("\n".join(sorted(job_ids)).encode("utf-8"))
    return digest.hexdigest()


def rank_key(seed: int, item_id: str) -> str:
    """A stable pseudo-random order key for `item_id` under `seed`."""
    return hashlib.sha256(f"{seed}:{item_id}".encode()).hexdigest()


def _group[T](items: Iterable[T], key: Callable[[T], Hashable]) -> dict[Hashable, list[T]]:
    groups: dict[Hashable, list[T]] = defaultdict(list)
    for item in items:
        groups[key(item)].append(item)
    return groups


def spread(
    members: Sequence[Candidate], count: int, seed: int, cell: Callable[[Candidate], str]
) -> list[Candidate]:
    """Up to `count` members, taking in turn from each cell (sorted by name) in hash order."""
    cells = _group(members, cell)
    queues = [
        sorted(cells[name], key=lambda c: rank_key(seed, c.job_id))
        for name in sorted(cells, key=str)
    ]
    taken: list[Candidate] = []
    depth = 0
    while len(taken) < count and any(depth < len(q) for q in queues):
        for queue in queues:
            if depth < len(queue) and len(taken) < count:
                taken.append(queue[depth])
        depth += 1
    return taken


def proportional(sizes: dict[str, int], total: int) -> dict[str, int]:
    """Largest-remainder split of `total` over groups by size; never above a group's size."""
    whole = sum(sizes.values())
    total = min(total, whole)
    if whole == 0:
        return dict.fromkeys(sizes, 0)
    quotas = {name: total * size // whole for name, size in sizes.items()}
    leftover = total - sum(quotas.values())
    by_remainder = sorted(sizes, key=lambda name: (-(total * sizes[name] % whole), name))
    for name in by_remainder[:leftover]:
        quotas[name] += 1
    return quotas


def draw_postings(
    candidates: Sequence[Candidate], *, size: int, seed: int, floor: int = ROLE_FLOOR
) -> list[Candidate]:
    """About `size` postings: role-family floors first, then proportional by source.

    When the floors alone exceed `size`, the floors win. The result is in a seeded shuffled
    order, so its position carries no stratum.
    """
    chosen: dict[str, Candidate] = {}
    for members in _group(candidates, lambda c: c.role_family).values():
        picks = spread(
            members, min(floor, len(members)), seed, lambda c: f"{c.source}|{c.seniority}"
        )
        chosen.update((c.job_id, c) for c in picks)
    rest = [c for c in candidates if c.job_id not in chosen]
    by_source = _group(rest, lambda c: c.source)
    quotas = proportional({str(k): len(v) for k, v in by_source.items()}, size - len(chosen))
    for source, members in by_source.items():
        picks = spread(
            members, quotas[str(source)], seed, lambda c: f"{c.role_family}|{c.seniority}"
        )
        chosen.update((c.job_id, c) for c in picks)
    return sorted(chosen.values(), key=lambda c: rank_key(seed, c.job_id))
