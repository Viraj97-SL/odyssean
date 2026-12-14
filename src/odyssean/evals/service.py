"""Labelling service: what the CLI and the page both call (SPEC-005 FR-4, FR-5, FR-8).

The service shows an item (posting text from the local cache, plus a persona's CV summary for
relevance pairs) and the allowed choices, and saves what the human chose. It never proposes,
fills in or ranks a label, and it holds no import of `odyssean.llm`, `odyssean.enrich` or
`odyssean.match`. Every save is appended to `data_dir/eval/<set>/labels.local.jsonl` at once, so
a session survives a restart.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from odyssean.evals.cache import CacheStatus, TextCache
from odyssean.evals.labels import (
    SET_PAIRS,
    SET_RELEVANCE,
    Decision,
    LabelRecord,
    LabelRejectedError,
    choices_for,
    validate_labels,
)
from odyssean.evals.rubric import DEFAULT_RUBRIC, approved_rubric_version
from odyssean.evals.sample_file import SampleFile, SampleItem, read_sample, set_dir
from odyssean.metrics.personas import PERSONAS, PersonaSpec

LABELS_LOCAL: Final = "labels.local.jsonl"
REPEAT_GAP: Final = 20  # labels made between an item and its re-presentation


@dataclass(frozen=True)
class ItemPart:
    heading: str
    text: str | None  # None: the local text is unavailable (purged, drifted or tampered)


@dataclass(frozen=True)
class ItemView:
    """Everything shown for one item. Deliberately nothing the system believes about it."""

    set_name: str
    item_id: str
    position: int
    total: int
    parts: tuple[ItemPart, ...]
    persona_text: str | None
    choices: dict[str, tuple[str | int, ...]]

    @property
    def available(self) -> bool:
        return all(part.text is not None for part in self.parts)


@dataclass(frozen=True)
class SetStatus:
    set_name: str
    total: int
    labelled: int
    skipped: int
    remaining: int
    repeats_total: int
    repeats_done: int


def _labels_path(data_dir: Path, set_name: str) -> Path:
    return set_dir(data_dir, set_name) / LABELS_LOCAL


def read_records(data_dir: Path, set_name: str) -> list[LabelRecord]:
    """Saved records in the order they were saved."""
    path = _labels_path(data_dir, set_name)
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [LabelRecord.model_validate_json(line) for line in lines if line.strip()]


def _append(data_dir: Path, record: LabelRecord) -> None:
    path = _labels_path(data_dir, record.set_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(record.model_dump_json() + "\n")


def _persona(persona_id: str | None) -> PersonaSpec | None:
    return next((p for p in PERSONAS if p.persona_id == persona_id), None)


def persona_text(persona_id: str | None) -> str | None:
    """A synthetic persona's CV summary (no name or contact details)."""
    persona = _persona(persona_id)
    if persona is None:
        return None
    roles = [f"{r.title}, {r.employer} ({r.start} to {r.end or 'now'})" for r in persona.roles]
    return "\n".join([persona.summary, *roles, "Skills: " + ", ".join(persona.skills)])


def _presentation(sample: SampleFile, records: list[LabelRecord]) -> list[tuple[SampleItem, bool]]:
    """Items still to present, as (item, is_repeat), in the order to show them."""
    primary_at = {r.item_id: i for i, r in enumerate(records) if not r.repeat}
    repeated = {r.item_id for r in records if r.repeat}
    by_id = {item.item_id: item for item in sample.items}
    due = [
        (by_id[i], True)
        for i in sample.repeats
        if i in primary_at and i not in repeated and len(records) - 1 - primary_at[i] >= REPEAT_GAP
    ]
    primary = [(item, False) for item in sample.items if item.item_id not in primary_at]
    late = [(by_id[i], True) for i in sample.repeats if i in primary_at and i not in repeated]
    return [*due, *primary, *late]


def _view(data_dir: Path, sample: SampleFile, item: SampleItem, position: int) -> ItemView:
    cache = TextCache(data_dir, sample.set_name)
    headings = ("Posting A", "Posting B") if sample.set_name == SET_PAIRS else ("Posting",)
    parts = []
    for heading, job_id, digest in zip(
        headings, item.job_ids, item.description_hashes, strict=True
    ):
        found = cache.lookup(job_id, digest)
        parts.append(ItemPart(heading, found.text if found.status is CacheStatus.OK else None))
    return ItemView(
        set_name=sample.set_name,
        item_id=item.item_id,
        position=position,
        total=len(sample.items) + len(sample.repeats),
        parts=tuple(parts),
        persona_text=persona_text(item.persona_id) if sample.set_name == SET_RELEVANCE else None,
        choices=choices_for(sample.set_name),
    )


def show_item(data_dir: Path, set_name: str, item_id: str | None = None) -> ItemView | None:
    """The next item to label, or the named one; None when every item is done."""
    sample = read_sample(data_dir, set_name)
    records = read_records(data_dir, set_name)
    pending = _presentation(sample, records)
    done = len(records)
    if item_id is None:
        return _view(data_dir, sample, pending[0][0], done + 1) if pending else None
    match = next((item for item, _ in pending if item.item_id == item_id), None)
    if match is None:
        raise LabelRejectedError(f"{item_id}: not an item to label (unknown or already done)")
    return _view(data_dir, sample, match, done + 1)


def save_label(
    data_dir: Path,
    set_name: str,
    item_id: str,
    choices: Mapping[str, Any] | None,
    *,
    skip: bool = False,
    rubric: Path = DEFAULT_RUBRIC,
) -> LabelRecord:
    """Save the human's explicit choice for one item; refuse anything else (FR-5, FR-8)."""
    rubric_version = approved_rubric_version(rubric)
    sample = read_sample(data_dir, set_name)
    records = read_records(data_dir, set_name)
    target = next(((i, r) for i, r in _presentation(sample, records) if i.item_id == item_id), None)
    if target is None:
        raise LabelRejectedError(f"{item_id}: not an item to label (unknown or already done)")
    item, is_repeat = target
    if skip and choices:
        raise LabelRejectedError("skip and a label are two different choices; give one")
    labels: dict[str, Any] = {}
    if not skip:
        if not choices:
            raise LabelRejectedError("choose a value for every field, or skip the item")
        if not _view(data_dir, sample, item, len(records) + 1).available:
            raise LabelRejectedError("the text is unavailable for this item; skip it")
        labels = validate_labels(set_name, dict(choices))
    record = LabelRecord(
        item_id=item.item_id,
        set_name=set_name,
        job_ids=item.job_ids,
        description_hashes=item.description_hashes,
        persona_id=item.persona_id,
        rubric_version=rubric_version,
        decision=Decision.SKIP if skip else Decision.LABELLED,
        labels=labels,
        repeat=is_repeat,
    )
    _append(data_dir, record)
    return record


def status(data_dir: Path, set_name: str) -> SetStatus:
    sample = read_sample(data_dir, set_name)
    records = read_records(data_dir, set_name)
    primary = [r for r in records if not r.repeat]
    return SetStatus(
        set_name=set_name,
        total=len(sample.items),
        labelled=sum(r.decision is Decision.LABELLED for r in primary),
        skipped=sum(r.decision is Decision.SKIP for r in primary),
        remaining=len(sample.items) - len(primary),
        repeats_total=len(sample.repeats),
        repeats_done=len(records) - len(primary),
    )


def repeat_share(total: int, share: float) -> int:
    """How many items to re-present for a given share (rounded up, at least one)."""
    return max(1, math.ceil(total * share)) if total else 0
