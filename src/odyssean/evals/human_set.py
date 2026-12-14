"""Frozen human label sets: canonical JSONL, SHA-256 and the manifest (SPEC-005 FR-6, L09).

Files live under `docs/evals/human/<set>/` as `labels.v<N>.jsonl` plus `manifest.json`. A frozen
file is never rewritten: a changed set becomes `labels.v<N+1>.jsonl` with a new manifest. Items
carry ids, `description_hash` values and labels only (`check_human_items` rejects text).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from odyssean.domain.errors import OdysseanError
from odyssean.metrics.golden import (
    HUMAN_DIR,
    MANIFEST_NAME,
    GoldenItem,
    check_human_items,
    is_human_dir,
)

LABELS_PATTERN: Final = "labels.v{version}.jsonl"
SHA_PATTERN: Final = r"^[0-9a-f]{64}$"


class HumanSetError(OdysseanError):
    """A human set cannot be written."""


class IntraRater(BaseModel):
    """The maintainer's agreement with themselves on re-presented items (FR-7)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    repeats: int = Field(ge=0)
    kappa: float | None = Field(default=None, ge=-1, le=1)
    pabak: float | None = Field(default=None, ge=-1, le=1)


class HumanManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    set_name: str = Field(min_length=1)
    set_version: int = Field(ge=1)
    rubric_version: str = Field(min_length=1)
    label_quality: Literal["human"] = "human"
    labeller_role: Literal["maintainer"] = "maintainer"
    seed: int
    corpus_id: str = Field(pattern=SHA_PATTERN)
    tool_version: str = Field(min_length=1)
    frozen_on: date
    labels_file: str = Field(pattern=r"^labels\.v\d+\.jsonl$")
    files: dict[str, str]  # file name -> SHA-256
    counts: dict[str, int]
    intra_rater: IntraRater | None = None
    arms_used: list[str] = Field(default_factory=list)  # retrieval arms that formed a pool


def canonical_jsonl(items: list[GoldenItem]) -> bytes:
    """One compact, key-sorted JSON object per line, sorted by item id, LF endings."""
    lines = [
        json.dumps(
            i.model_dump(mode="json", exclude_none=True), sort_keys=True, separators=(",", ":")
        )
        for i in sorted(items, key=lambda i: i.item_id)
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@dataclass(frozen=True)
class SetMeta:
    """The manifest fields that are not derived from the written file."""

    set_name: str
    set_version: int
    rubric_version: str
    seed: int
    corpus_id: str
    tool_version: str
    frozen_on: date
    intra_rater: IntraRater | None = None
    arms_used: tuple[str, ...] = ()
    skipped: int = 0  # items the human skipped: counted here, not written to the labels file


def write_human_set(root: Path, items: list[GoldenItem], meta: SetMeta) -> HumanManifest:
    """Write `labels.v<N>.jsonl` and `manifest.json` under `root` (a docs/evals/human folder).

    Refuses a folder outside docs/evals/human and an existing frozen version.
    """
    if not is_human_dir(root):
        raise HumanSetError(f"human sets are written only under docs/evals/{HUMAN_DIR}/")
    name = LABELS_PATTERN.format(version=meta.set_version)
    target = root / name
    if target.exists():
        raise HumanSetError(f"{name} is frozen; write a new version instead")
    root.mkdir(parents=True, exist_ok=True)
    target.write_bytes(canonical_jsonl(items))
    counts = {"items": len(items), **Counter(i.split.value for i in items)}
    if meta.skipped:
        counts["skipped"] = meta.skipped
    built = HumanManifest(
        set_name=meta.set_name,
        set_version=meta.set_version,
        rubric_version=meta.rubric_version,
        seed=meta.seed,
        corpus_id=meta.corpus_id,
        tool_version=meta.tool_version,
        frozen_on=meta.frozen_on,
        labels_file=name,
        files={name: sha256_file(target)},
        counts=counts,
        intra_rater=meta.intra_rater,
        arms_used=list(meta.arms_used),
    )
    (root / MANIFEST_NAME).write_text(
        json.dumps(built.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return built


def read_manifest(root: Path) -> HumanManifest:
    return HumanManifest.model_validate_json((root / MANIFEST_NAME).read_text(encoding="utf-8"))


def _load(root: Path, manifest: HumanManifest) -> tuple[list[GoldenItem], list[str]]:
    path = root / manifest.labels_file
    if not path.is_file():
        return [], [f"{manifest.labels_file}: missing"]
    problems: list[str] = []
    if manifest.files.get(manifest.labels_file) != sha256_file(path):
        problems.append(f"{manifest.labels_file}: sha256 differs from the manifest")
    items: list[GoldenItem] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        try:
            items.append(GoldenItem.model_validate_json(line))
        except ValidationError:
            problems.append(f"{manifest.labels_file}:{number}: not a valid human item")
    return items, problems


def check_human_set(root: Path) -> list[str]:
    """Every violation in one human set folder: hash, schema, text, and where it lives."""
    try:
        manifest = read_manifest(root)
    except (OSError, ValueError):
        return [f"{MANIFEST_NAME}: missing or invalid"]
    items, problems = _load(root, manifest)
    problems.extend(check_human_items(items, root))
    if len({i.item_id for i in items}) != len(items):
        problems.append("duplicate item_id")
    if manifest.counts.get("items") != len(items):
        problems.append(f"{MANIFEST_NAME}: item count differs from the file")
    return problems


def find_human_sets(evals_root: Path) -> list[Path]:
    """Set folders under `<evals_root>/human` that hold a manifest."""
    base = evals_root / HUMAN_DIR
    if not base.is_dir():
        return []
    return sorted(d for d in base.iterdir() if d.is_dir() and (d / MANIFEST_NAME).exists())
