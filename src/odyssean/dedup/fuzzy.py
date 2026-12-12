"""Fuzzy de-duplication: MinHash LSH over company plus the start of the description (FR-18).

Ported from the v0.x `DedupStore`. The title is deliberately NOT part of the shingles: boards
reword titles far more than bodies, and a title in the shingle stream shifts every shingle near
the boundary and drags Jaccard below the threshold for exactly the reposts we want to catch
(docs/LEARNINGS.md). Merges happen only within one `company_norm`, so a posting from an agency
is never merged with another company's (FR-20). All parameters are configuration.
"""

from __future__ import annotations

from collections.abc import Iterable

from datasketch import MinHash, MinHashLSH

from odyssean.config.settings import DedupSettings
from odyssean.dedup.exact import fold_text
from odyssean.dedup.models import Candidate, Merge, MergeRule


def shingles(company_norm: str, description: str, params: DedupSettings) -> set[str]:
    """Word shingles of the company and the first characters of the description.

    A description with fewer words than one shingle has no signal and yields an empty set, so
    two empty postings from one company do not match on the company name alone.
    """
    body = fold_text(description)[: params.description_prefix_chars].split()
    if len(body) < params.shingle_size:
        return set()
    words = [*fold_text(company_norm).split(), *body]
    size = params.shingle_size
    return {" ".join(words[i : i + size]) for i in range(len(words) - size + 1)}


def signature(cand: Candidate, params: DedupSettings) -> MinHash | None:
    """MinHash of a candidate, or None when it has no shingles."""
    grams = shingles(cand.company_norm, cand.description_text, params)
    if not grams:
        return None
    mh = MinHash(num_perm=params.num_perm)
    for gram in sorted(grams):
        mh.update(gram.encode("utf-8"))
    return mh


def fuzzy_merges(candidates: Iterable[Candidate], params: DedupSettings) -> list[Merge]:
    """Merge each posting into the earliest same-company posting at or above the threshold.

    Candidates are visited oldest first and only unmerged ones enter the index, so the earliest
    member of a cluster is canonical and the result does not depend on input order.
    """
    lsh = MinHashLSH(threshold=params.threshold, num_perm=params.num_perm)
    company_of: dict[str, str] = {}
    hashes: dict[str, MinHash] = {}
    merges: list[Merge] = []
    for cand in sorted(candidates, key=lambda c: c.order):
        mh = signature(cand, params)
        if mh is None:
            continue
        best = _best_match(lsh, mh, cand.company_norm, company_of, hashes, params.threshold)
        if best is None:
            lsh.insert(cand.job_id, mh)
            company_of[cand.job_id] = cand.company_norm
            hashes[cand.job_id] = mh
        else:
            merges.append(Merge(cand.job_id, best[0], MergeRule.MINHASH_LSH, best[1]))
    return merges


def _best_match(
    lsh: MinHashLSH,
    mh: MinHash,
    company_norm: str,
    company_of: dict[str, str],
    hashes: dict[str, MinHash],
    threshold: float,
) -> tuple[str, float] | None:
    scored = [
        (-float(mh.jaccard(hashes[key])), key)
        for key in lsh.query(mh)
        if company_of[key] == company_norm
    ]
    qualifying = sorted(item for item in scored if -item[0] >= threshold)
    return (qualifying[0][1], -qualifying[0][0]) if qualifying else None
