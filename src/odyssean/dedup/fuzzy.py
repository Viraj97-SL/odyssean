"""Fuzzy de-duplication: MinHash LSH over company plus the start of the description (FR-18).

Ported from the v0.x `DedupStore`. The title is deliberately NOT part of the shingles: boards
reword titles far more than bodies, and a title in the shingle stream shifts every shingle near
the boundary and drags Jaccard below the threshold for exactly the reposts we want to catch
(docs/LEARNINGS.md). Merges happen only within one `company_norm`, so a posting from an agency
is never merged with another company's (FR-20). All parameters are configuration.

Two guards stop distinct roles of one employer merging (see docs/plans/notes/dedup-overmerge.md):
text that recurs across a company's postings (boilerplate) is removed before the description
prefix is cut, and two postings merge only when their titles and locations share enough words.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from functools import cache
from typing import Final

from datasketch import MinHash, MinHashLSH

from odyssean.config.settings import DedupSettings
from odyssean.dedup.exact import fold_text
from odyssean.dedup.models import Candidate, Merge, MergeRule

_SENIORITY_WORDS: Final = frozenset(
    {
        *("junior", "jr", "senior", "sr", "staff", "lead", "principal", "associate"),
        *("intern", "internship", "graduate", "grad", "apprentice"),
        *("director", "head", "vp", "chief"),
    }
)


def _grams(words: list[str], size: int) -> set[str]:
    return {" ".join(words[i : i + size]) for i in range(len(words) - size + 1)}


def strip_boilerplate(words: list[str], boilerplate: frozenset[str], size: int) -> list[str]:
    """Drop every word covered by a boilerplate shingle."""
    covered = [False] * len(words)
    for i in range(len(words) - size + 1):
        if " ".join(words[i : i + size]) in boilerplate:
            covered[i : i + size] = [True] * size
    return [w for w, hit in zip(words, covered, strict=True) if not hit]


def shingles(
    company_norm: str,
    description: str,
    params: DedupSettings,
    boilerplate: frozenset[str] = frozenset(),
    *,
    words: list[str] | None = None,
) -> set[str]:
    """Word shingles of the company and the first characters of the description.

    `words` is the folded, split description when the caller already has it (it is not
    recomputed for every pass over the candidates).

    Boilerplate shingles are removed from the description first, so the prefix window sees the
    posting's own text. A description with fewer words than one shingle has no signal and yields
    an empty set, so two empty postings from one company do not match on the company name alone.
    """
    words = fold_text(description).split() if words is None else words
    kept = strip_boilerplate(words, boilerplate, params.shingle_size) if boilerplate else words
    body = " ".join(kept)[: params.description_prefix_chars].split()
    if len(body) < params.shingle_size:
        return set()
    return _grams([*fold_text(company_norm).split(), *body], params.shingle_size)


def company_boilerplate(
    candidates: Iterable[Candidate],
    params: DedupSettings,
    words: Mapping[str, list[str]] | None = None,
) -> dict[str, frozenset[str]]:
    """Per company, the shingles shared by postings with many distinct titles.

    Reposts of one role share a text but few titles; an intro repeated across unrelated roles
    spans many titles, which is what marks it as boilerplate.
    """
    titles: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for cand in candidates:
        title = fold_text(cand.title)
        folded = words[cand.job_id] if words else fold_text(cand.description_text).split()
        for gram in _grams(folded, params.shingle_size):
            titles[cand.company_norm][gram].add(title)
    return {
        company: frozenset(
            g for g, seen in grams.items() if len(seen) >= params.boilerplate_min_titles
        )
        for company, grams in titles.items()
    }


def _words(text: str) -> set[str]:
    """Folded words longer than one character (drops the \"m/w/d\" of German job titles)."""
    return {w for w in fold_text(text).split() if len(w) > 1}


def _overlap_ok(a: str, b: str, min_overlap: float) -> bool:
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return True  # no signal: do not block
    return len(wa & wb) / min(len(wa), len(wb)) >= min_overlap


def _seniority(title: str) -> frozenset[str]:
    return frozenset(_words(title) & _SENIORITY_WORDS)


def title_compatible(a: str, b: str, min_overlap: float) -> bool:
    """True unless the titles name different seniorities or share too few words.

    An unmarked title ("ML Engineer") may be a reworded "Senior ML Engineer", so seniority only
    vetoes when both titles carry one and they differ ("Staff" vs "Senior", "New Grad" vs "Intern").
    """
    sa, sb = _seniority(a), _seniority(b)
    if sa and sb and sa != sb:
        return False
    return _overlap_ok(a, b, min_overlap)


def location_compatible(a: str, b: str, min_overlap: float) -> bool:
    """True when the locations share enough words ("London" vs "London, United Kingdom")."""
    return _overlap_ok(a, b, min_overlap)


@cache
def _permutations(num_perm: int) -> MinHash:
    """A MinHash whose permutations are shared by every signature of this size."""
    return MinHash(num_perm=num_perm)


def signature(
    cand: Candidate,
    params: DedupSettings,
    boilerplate: frozenset[str] = frozenset(),
    words: list[str] | None = None,
) -> MinHash | None:
    """MinHash of a candidate, or None when it has no shingles."""
    grams = shingles(cand.company_norm, cand.description_text, params, boilerplate, words=words)
    if not grams:
        return None
    shared = _permutations(params.num_perm)
    mh = MinHash(num_perm=params.num_perm, permutations=shared.permutations, scheme=shared.scheme)
    mh.update_batch([gram.encode("utf-8") for gram in sorted(grams)])
    return mh


def fuzzy_merges(candidates: Iterable[Candidate], params: DedupSettings) -> list[Merge]:
    """Merge each posting into the earliest same-company posting at or above the threshold.

    Candidates are visited oldest first and only unmerged ones enter the index, so the earliest
    member of a cluster is canonical and the result does not depend on input order.
    """
    ordered = sorted(candidates, key=lambda c: c.order)
    words = {c.job_id: fold_text(c.description_text).split() for c in ordered}
    boilerplate = company_boilerplate(ordered, params, words)
    index = _Index(params)
    merges: list[Merge] = []
    for cand in ordered:
        mh = signature(
            cand,
            params,
            boilerplate.get(cand.company_norm, frozenset()),
            words[cand.job_id],
        )
        if mh is None:
            continue
        best = index.best_match(cand, mh)
        if best is None:
            index.add(cand, mh)
        else:
            merges.append(Merge(cand.job_id, best[0], MergeRule.MINHASH_LSH, best[1]))
    return merges


class _Index:
    """LSH index of the unmerged postings plus what is needed to vet a candidate match."""

    def __init__(self, params: DedupSettings) -> None:
        self.params = params
        self.lsh = MinHashLSH(threshold=params.threshold, num_perm=params.num_perm)
        self.members: dict[str, Candidate] = {}
        self.hashes: dict[str, MinHash] = {}

    def add(self, cand: Candidate, mh: MinHash) -> None:
        self.lsh.insert(cand.job_id, mh)
        self.members[cand.job_id] = cand
        self.hashes[cand.job_id] = mh

    def _compatible(self, other: Candidate, cand: Candidate) -> bool:
        p = self.params
        return (
            other.company_norm == cand.company_norm
            and title_compatible(other.title, cand.title, p.title_min_overlap)
            and location_compatible(other.location_raw, cand.location_raw, p.location_min_overlap)
        )

    def best_match(self, cand: Candidate, mh: MinHash) -> tuple[str, float] | None:
        """Most similar compatible same-company posting at or above the threshold."""
        scored = [
            (-float(mh.jaccard(self.hashes[key])), key)
            for key in self.lsh.query(mh)
            if self._compatible(self.members[key], cand)
        ]
        qualifying = sorted(item for item in scored if -item[0] >= self.params.threshold)
        return (qualifying[0][1], -qualifying[0][0]) if qualifying else None
