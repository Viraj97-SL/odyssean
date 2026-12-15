"""The posting set an EXP-020 run reads (FR-17): postings with their human labels.

Built locally by joining the committed posting labels (ids, hashes, labels) with the git-ignored
text cache, so the file holds posting text and is never committed. A label the human marked
`unsure` becomes `None` for that field and leaves that field's metrics; a posting without a
salary label leaves the salary metrics only (Decision 9). A posting whose cached text is missing,
drifted or tampered refuses the whole build.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from odyssean.evals.cache import CacheStatus, TextCache
from odyssean.evals.labels import UNSURE, SalaryLabel
from odyssean.evals.pair_set import PairSetError
from odyssean.evals.pair_set_build import posting_title, read_frozen_items
from odyssean.metrics.golden import HUMAN_DIR, GoldenItem, is_human_dir


class EnrichSetError(PairSetError):
    """The posting-set file is missing, unreadable or invalid, or cannot be built."""


class EnrichItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    item_id: str = Field(min_length=1)
    job_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    text: str
    role_family: str | None = None
    seniority: str | None = None
    salary: SalaryLabel | None = None


class EnrichSet(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    items: list[EnrichItem] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> EnrichSet:
        ids = [i.item_id for i in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate item_id")
        return self


@dataclass(frozen=True)
class BuiltEnrichSet:
    enrich_set: EnrichSet
    unsure_fields: int  # role-family or seniority labels the maintainer marked unsure


def load_enrich_set(path: Path) -> tuple[EnrichSet, str]:
    """The validated posting set and the SHA-256 of the file's bytes."""
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise EnrichSetError(f"cannot read the posting set {path}") from exc
    try:
        return EnrichSet.model_validate_json(raw), hashlib.sha256(raw).hexdigest()
    except ValidationError as exc:
        raise EnrichSetError(
            f"invalid posting set {path.name}: {exc.error_count()} errors"
        ) from exc


def _choice(value: Any) -> str | None:
    return value if isinstance(value, str) and value != UNSURE else None


def build_enrich_set(
    data_dir: Path, evals_root: Path, set_name: str = "postings"
) -> BuiltEnrichSet:
    """One item per frozen, labelled posting."""
    items = read_frozen_items(evals_root / HUMAN_DIR / set_name)
    cache = TextCache(data_dir, set_name)
    built: list[EnrichItem] = []
    unavailable: list[str] = []
    unsure = 0
    for item in items:
        role, level = _choice(item.labels.get("role_family")), _choice(item.labels.get("seniority"))
        unsure += (role is None) + (level is None)
        (job_id,), (digest,) = item.input["job_ids"], item.input["description_hashes"]
        looked_up = cache.lookup(job_id, digest)
        if looked_up.status is not CacheStatus.OK or looked_up.text is None:
            unavailable.append(item.item_id)
            continue
        built.append(_item(item, job_id, looked_up.text, role, level))
    if unavailable:
        raise EnrichSetError(
            f"{len(unavailable)} item(s) have unavailable local text (e.g. {unavailable[0]}); "
            "restore the local text cache"
        )
    if not built:
        raise EnrichSetError("the frozen set has no labelled postings")
    return BuiltEnrichSet(EnrichSet(items=sorted(built, key=lambda i: i.item_id)), unsure)


def _item(
    item: GoldenItem, job_id: str, text: str, role: str | None, level: str | None
) -> EnrichItem:
    raw_salary = item.labels.get("salary")
    return EnrichItem(
        item_id=item.item_id,
        job_id=job_id,
        title=posting_title(text),
        text=text,
        role_family=role,
        seniority=level,
        salary=None if raw_salary is None else SalaryLabel.model_validate(raw_salary),
    )


def write_enrich_set(enrich_set: EnrichSet, target: Path) -> None:
    """Write the (text-bearing) posting file; never inside the committed human-label folder."""
    if is_human_dir(target):
        raise EnrichSetError("the posting set holds posting text; not under docs/evals/human")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(enrich_set.model_dump_json(indent=1), encoding="utf-8", newline="\n")
