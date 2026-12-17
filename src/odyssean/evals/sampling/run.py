"""`eval sample`: draw the three labelling sets from the local database (SPEC-005 FR-1..FR-3).

Writes, per set, `data_dir/eval/<set>/sample.json` (ids, description hashes and the seed, in a
seeded shuffled order) and fills the local text cache with the PII-stripped text. Nothing
here, and nothing in the files, says what any item "should" be labelled. A set that already has
saved labels is never re-sampled: that would orphan them.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from sqlalchemy import Engine

from odyssean.domain.errors import OdysseanError
from odyssean.domain.policy import Publication
from odyssean.evals.cache import TextCache
from odyssean.evals.labels import SET_PAIRS, SET_POSTINGS, SET_RELEVANCE
from odyssean.evals.sample_file import SampleFile, SampleItem, set_dir, write_sample
from odyssean.evals.sampling.cvpairs import draw_for_personas, rank_arms
from odyssean.evals.sampling.duplicates import draw_duplicate_pairs
from odyssean.evals.sampling.reader import (
    read_candidates,
    read_open_jobs,
    read_pair_rows,
    read_texts,
)
from odyssean.evals.sampling.sample import corpus_id, draw_postings, rank_key
from odyssean.metrics.personas import PERSONAS

REPEAT_SHARE: Final = 0.10
LABELS_LOCAL: Final = "labels.local.jsonl"


class SampleExistsError(OdysseanError):
    """Labels were already saved for this set; re-sampling would orphan them."""


@dataclass(frozen=True)
class SampleSizes:
    postings: int = 200
    pairs: int = 100
    per_persona: int = 50


def _repeats(item_ids: Sequence[str], seed: int) -> tuple[str, ...]:
    count = min(len(item_ids), max(1, round(len(item_ids) * REPEAT_SHARE))) if item_ids else 0
    ordered = sorted(item_ids, key=lambda i: rank_key(seed, f"repeat:{i}"))
    return tuple(sorted(ordered[:count]))


def _pair_id(first: str, second: str) -> str:
    return "pair-" + hashlib.sha256(f"{first}|{second}".encode()).hexdigest()[:12]


def _posting_items(
    engine: Engine, policies: Mapping[str, Publication], size: int, seed: int
) -> tuple[str, tuple[SampleItem, ...]]:
    candidates = read_candidates(engine, policies)
    drawn = draw_postings(candidates, size=size, seed=seed)
    items = tuple(
        SampleItem(item_id=c.job_id, job_ids=(c.job_id,), description_hashes=(c.description_hash,))
        for c in drawn
    )
    return corpus_id(c.job_id for c in candidates), items


def build_samples(
    engine: Engine,
    policies: Mapping[str, Publication],
    data_dir: Path,
    *,
    seed: int,
    sizes: SampleSizes = SampleSizes(),
) -> dict[str, SampleFile]:
    """Draw all three sets, cache their texts and write the sample files."""
    for name in (SET_POSTINGS, SET_PAIRS, SET_RELEVANCE):
        if (set_dir(data_dir, name) / LABELS_LOCAL).exists():
            raise SampleExistsError(f"'{name}' already has saved labels; it is not re-sampled")
    corpus, posting_items = _posting_items(engine, policies, sizes.postings, seed)
    pairs = draw_duplicate_pairs(read_pair_rows(engine, policies), size=sizes.pairs, seed=seed)
    pair_items = tuple(
        SampleItem(
            item_id=_pair_id(p.first_id, p.second_id),
            job_ids=(p.first_id, p.second_id),
            description_hashes=(p.first_hash, p.second_hash),
        )
        for p in pairs.pairs
    )
    jobs = read_open_jobs(engine, policies)
    hashes = {j.job_id: j.description_hash for j in jobs}
    arms = {p.persona_id: rank_arms(p, jobs) for p in PERSONAS}
    draws = draw_for_personas(arms, [j.job_id for j in jobs], hashes, sizes.per_persona, seed)
    relevance_items = tuple(
        sorted(
            (
                SampleItem(
                    item_id=f"rel-{persona_id}-{pair.job_id}",
                    job_ids=(pair.job_id,),
                    description_hashes=(pair.description_hash,),
                    persona_id=persona_id,
                )
                for persona_id, draw in draws.items()
                for pair in draw.pairs
            ),
            key=lambda item: rank_key(seed, item.item_id),
        )
    )
    used = tuple(sorted({a for draw in draws.values() for a in draw.arms}))
    built = {
        SET_POSTINGS: (posting_items, ()),
        SET_PAIRS: (pair_items, ()),
        SET_RELEVANCE: (relevance_items, used),
    }
    samples: dict[str, SampleFile] = {}
    for name, (items, arms_used) in built.items():
        ids = [i.item_id for i in items]
        samples[name] = SampleFile(
            set_name=name,
            seed=seed,
            corpus_id=corpus,
            items=items,
            repeats=_repeats(ids, seed),
            arms_used=arms_used,
        )
        texts = read_texts(engine, [j for i in items for j in i.job_ids])
        TextCache(data_dir, name).add_all(texts)
        write_sample(data_dir, samples[name])
    return samples
