"""Build the EXP-019 pair set from the frozen human relevance labels (SPEC-005 FR-16).

The frozen set holds ids, description hashes and grades only. This module joins it with the local,
git-ignored text cache and the synthetic persona CVs, so the resulting file holds posting text and
must never be committed. A posting whose cached text is missing, drifted or tampered refuses the
whole build: a grade is never paired with text it was not given for.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from odyssean.evals.cache import CacheStatus, TextCache
from odyssean.evals.human_set import check_human_set, read_manifest
from odyssean.evals.pair_set import MAX_GRADE, PairCandidate, PairQuery, PairSet, PairSetError
from odyssean.evals.sampling.cvpairs import persona_query
from odyssean.metrics.golden import HUMAN_DIR, GoldenItem, is_human_dir
from odyssean.metrics.personas import PERSONAS

MAX_TITLE_CHARS = 120


@dataclass(frozen=True)
class BuiltPairSet:
    pair_set: PairSet
    unsure_skipped: int  # items the maintainer graded "unsure": they carry no grade


def posting_title(text: str) -> str:
    """The cache keeps no title, so the posting's first line stands in for it."""
    first = next((line.strip() for line in text.splitlines() if line.strip()), "posting")
    return first[:MAX_TITLE_CHARS]


def read_frozen_items(root: Path) -> list[GoldenItem]:
    if not (root / "manifest.json").is_file():
        raise PairSetError(f"no frozen set at {root}; run `odyssean eval freeze` first")
    problems = check_human_set(root)
    if problems:
        raise PairSetError(f"frozen set is not valid: {problems[0]}")
    manifest = read_manifest(root)
    lines = (root / manifest.labels_file).read_text(encoding="utf-8").splitlines()
    return [GoldenItem.model_validate_json(line) for line in lines]


def build_pair_set(data_dir: Path, evals_root: Path, set_name: str = "relevance") -> BuiltPairSet:
    """One query per persona, one graded candidate per frozen, graded item."""
    items = read_frozen_items(evals_root / HUMAN_DIR / set_name)
    cache = TextCache(data_dir, set_name)
    personas = {p.persona_id: p for p in PERSONAS}
    by_persona: dict[str, list[PairCandidate]] = defaultdict(list)
    unavailable: list[str] = []
    unsure = 0
    for item in items:
        grade = item.labels.get("grade")
        persona_id = item.input.get("persona_id")
        if persona_id not in personas:
            raise PairSetError(f"{item.item_id}: not a relevance item of a known persona")
        if not isinstance(grade, int) or isinstance(grade, bool) or not 0 <= grade <= MAX_GRADE:
            unsure += 1
            continue
        (job_id,), (digest,) = item.input["job_ids"], item.input["description_hashes"]
        looked_up = cache.lookup(job_id, digest)
        if looked_up.status is not CacheStatus.OK or looked_up.text is None:
            unavailable.append(item.item_id)
            continue
        by_persona[persona_id].append(
            PairCandidate(
                job_id=job_id, title=posting_title(looked_up.text), text=looked_up.text, grade=grade
            )
        )
    if unavailable:
        raise PairSetError(
            f"{len(unavailable)} item(s) have unavailable local text (e.g. {unavailable[0]}); "
            "restore the local text cache"
        )
    queries = [
        PairQuery(
            query_id=persona_id,
            cv_text=persona_query(personas[persona_id]),
            candidates=sorted(candidates, key=lambda c: c.job_id),
        )
        for persona_id, candidates in sorted(by_persona.items())
    ]
    if not queries:
        raise PairSetError("the frozen set has no graded items")
    return BuiltPairSet(PairSet(queries=queries), unsure)


def write_pair_set(pair_set: PairSet, target: Path) -> None:
    """Write the (text-bearing) pair file; never inside the committed human-label folder."""
    if is_human_dir(target):
        raise PairSetError("the pair set holds posting text; not under docs/evals/human")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(pair_set.model_dump_json(indent=1), encoding="utf-8", newline="\n")
