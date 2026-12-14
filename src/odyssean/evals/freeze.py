"""`eval freeze` and `eval verify` (SPEC-005 FR-7, L13).

Freeze turns the local working labels into the committed human set. It refuses while an item has
no decision or a consistency repeat has not been shown. Skipped items are counted, not frozen.
Items are split into `dev` and `held_out` by the sample's seed, stratified by the main label, and
the manifest records the maintainer's own agreement with themselves on the repeats (Cohen's kappa
and PABAK on the main label). Verify recomputes file hashes; a posting whose local text is gone,
changed or tampered is reported `unavailable`, never as a wrong label.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final

from odyssean import __version__
from odyssean.domain.errors import OdysseanError
from odyssean.evals.cache import CacheStatus, TextCache
from odyssean.evals.human_set import (
    HumanManifest,
    IntraRater,
    SetMeta,
    check_human_set,
    read_manifest,
    write_human_set,
)
from odyssean.evals.labels import (
    SET_PAIRS,
    SET_POSTINGS,
    SET_RELEVANCE,
    Decision,
    LabelRecord,
    choices_for,
    to_golden_item,
)
from odyssean.evals.sample_file import SampleFile, read_sample
from odyssean.evals.sampling.sample import rank_key
from odyssean.evals.service import read_records
from odyssean.metrics.agreement import cohens_kappa, pabak
from odyssean.metrics.golden import HUMAN_DIR, GoldenItem, Split

HELD_OUT_SHARE: Final = 0.5
MAIN_FIELD: Final = {SET_POSTINGS: "role_family", SET_PAIRS: "duplicate", SET_RELEVANCE: "grade"}


class FreezeRefusedError(OdysseanError):
    """The set cannot be frozen yet (unlabelled items, missing repeats, mixed rubric versions)."""


@dataclass(frozen=True)
class VerifyReport:
    problems: list[str]
    unavailable: list[str]  # item ids whose local text cannot be shown (not label errors)


def _primary_and_repeats(
    sample: SampleFile, records: list[LabelRecord]
) -> tuple[dict[str, LabelRecord], dict[str, LabelRecord]]:
    primary = {r.item_id: r for r in records if not r.repeat}
    repeats = {r.item_id: r for r in records if r.repeat}
    missing = [i.item_id for i in sample.items if i.item_id not in primary]
    if missing:
        raise FreezeRefusedError(f"{len(missing)} unlabelled item(s); label or skip every item")
    pending = [i for i in sample.repeats if i not in repeats]
    if pending:
        raise FreezeRefusedError(f"{len(pending)} repeat item(s) not shown yet; finish them first")
    if len({r.rubric_version for r in records}) > 1:
        raise FreezeRefusedError("labels were made under more than one rubric version")
    return primary, repeats


def _intra_rater(
    set_name: str, primary: dict[str, LabelRecord], repeats: dict[str, LabelRecord]
) -> IntraRater:
    field = MAIN_FIELD[set_name]
    first: list[Any] = []
    second: list[Any] = []
    for item_id, again in repeats.items():
        before = primary[item_id]
        if before.decision is Decision.LABELLED and again.decision is Decision.LABELLED:
            first.append(before.labels[field])
            second.append(again.labels[field])
    if not first:
        return IntraRater(repeats=len(repeats))
    categories = list(choices_for(set_name)[field])
    return IntraRater(
        repeats=len(first),
        kappa=round(cohens_kappa(first, second), 4),
        pabak=round(pabak(first, second, categories=categories), 4),
    )


def split_items(
    records: list[LabelRecord], set_name: str, seed: int, held_out_share: float
) -> list[GoldenItem]:
    """Items with a seeded split, stratified by the main label (a stratum of one stays dev)."""
    field = MAIN_FIELD[set_name]
    strata: dict[str, list[LabelRecord]] = defaultdict(list)
    for record in records:
        strata[str(record.labels[field])].append(record)
    items: list[GoldenItem] = []
    for key in sorted(strata):
        ordered = sorted(strata[key], key=lambda r: rank_key(seed, r.item_id))
        held = int(len(ordered) * held_out_share)
        items += [
            to_golden_item(r, Split.HELD_OUT if n < held else Split.DEV)
            for n, r in enumerate(ordered)
        ]
    return items


def _next_version(root: Path) -> int:
    existing = [int(p.stem.split(".v")[1]) for p in root.glob("labels.v*.jsonl")]
    return max(existing, default=0) + 1


def freeze(
    data_dir: Path,
    set_name: str,
    evals_root: Path,
    *,
    today: date,
    held_out_share: float = HELD_OUT_SHARE,
) -> HumanManifest:
    """Write `<evals_root>/human/<set>/labels.v<N>.jsonl` and its manifest; returns the manifest."""
    sample = read_sample(data_dir, set_name)
    primary, repeats = _primary_and_repeats(sample, read_records(data_dir, set_name))
    labelled = [r for r in primary.values() if r.decision is Decision.LABELLED]
    root = evals_root / HUMAN_DIR / set_name
    meta = SetMeta(
        set_name=set_name,
        set_version=_next_version(root),
        rubric_version=next(iter(primary.values())).rubric_version,
        seed=sample.seed,
        corpus_id=sample.corpus_id,
        tool_version=__version__,
        frozen_on=today,
        intra_rater=_intra_rater(set_name, primary, repeats),
        arms_used=sample.arms_used,
        skipped=len(primary) - len(labelled),
    )
    items = split_items(labelled, set_name, sample.seed, held_out_share)
    return write_human_set(root, items, meta)


def verify(data_dir: Path, evals_root: Path, set_name: str) -> VerifyReport:
    """Hash and schema problems of the frozen set, and items whose local text is unavailable."""
    root = evals_root / HUMAN_DIR / set_name
    problems = check_human_set(root)
    if problems:
        return VerifyReport(problems, [])
    manifest = read_manifest(root)
    cache = TextCache(data_dir, set_name)
    unavailable: list[str] = []
    path = root / manifest.labels_file
    for line in path.read_text(encoding="utf-8").splitlines():
        item = GoldenItem.model_validate_json(line)
        pairs = zip(item.input["job_ids"], item.input["description_hashes"], strict=True)
        if any(
            cache.lookup(job_id, digest).status is not CacheStatus.OK for job_id, digest in pairs
        ):
            unavailable.append(item.item_id)
    return VerifyReport([], sorted(unavailable))
