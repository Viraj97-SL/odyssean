"""Golden-set schema and hygiene checks (FR-35, AC-35).

A golden set lives in `docs/evals/<stage>/` (layout: TEST_STRATEGY section 5.1). Its labels come
from two different LLMs plus a third as adjudicator (decision D4), so every set is silver
(`label_quality: silver_ai`); the small `sanity/` subset is synthetic with ground truth known by
construction (`synthetic_known`). `check_golden_set` returns plain-text violations and never
repeats the offending value, so a PII hit does not leak into logs or CI output.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Self

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError, model_validator

from odyssean.metrics.personas import mask_synthetic_canaries
from odyssean.pii.names import strip_names
from odyssean.pii.strip import strip_pii

KAPPA_FLOOR: Final = 0.6  # TEST_STRATEGY 5.2 step 4: fixed, not provisional
MAX_FILE_BYTES: Final = 20 * 1024 * 1024
MANIFEST_NAME: Final = "manifest.json"
SANITY_DIR: Final = "sanity"
TEXT_SUFFIXES: Final = frozenset(
    {".md", ".json", ".jsonl", ".txt", ".yaml", ".yml", ".csv", ".toml", ".lock"}
)
# Folders with their own layout (no golden.jsonl, rubric or kappa): not golden sets, but still
# scanned. They may plant fiction-range PII canaries; `cv_parse` also holds PDF and DOCX files.
OWN_LAYOUT_DIRS: Final = frozenset({"cv_parse", "pii", "fairness", "redteam", "human", "analyst"})
CANARY_DIRS: Final = frozenset({"cv_parse", "pii", "fairness", "redteam"})
BINARY_DIRS: Final = frozenset({"cv_parse"})
BINARY_SUFFIXES: Final = frozenset({".pdf", ".docx"})
HUMAN_DIR: Final = "human"  # the only place `human` labels may live (SPEC-005 FR-6)
# Keys that would carry posting or CV text; human items hold ids, hashes and labels only.
HUMAN_TEXT_KEYS: Final = frozenset(
    {"description", "description_text", "text", "body", "title", "posting_text", "cv_text", "url"}
)
_PHRASE_DOCS: Final = ("README.md", "rubric.md")
_MISLABEL: Final = re.compile(r"\bgold(?:[- ]standard)?\b|human[- ]label", re.IGNORECASE)
_NEGATION: Final = re.compile(r"\b(?:not|never|no|nothing|isn't|aren't|without)\b", re.IGNORECASE)


class LabelQuality(StrEnum):
    SILVER_AI = "silver_ai"
    SYNTHETIC_KNOWN = "synthetic_known"
    HUMAN = "human"  # the maintainer's own labels (SPEC-005); only under docs/evals/human/


class Provenance(StrEnum):
    SYNTHETIC = "synthetic"
    PUBLIC = "public"


class Split(StrEnum):
    DEV = "dev"
    HELD_OUT = "held_out"
    SANITY = "sanity"


class GoldenItem(BaseModel):
    """One labelled example. `input` and `labels` are stage-specific and documented per stage."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    item_id: str = Field(min_length=1)
    split: Split
    label_quality: LabelQuality
    provenance: Provenance
    source_url: HttpUrl | None = None
    input: dict[str, Any] = Field(min_length=1)
    labels: dict[str, Any] = Field(min_length=1)
    adjudicated: bool = False

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        is_sanity = self.split is Split.SANITY
        if is_sanity != (self.label_quality is LabelQuality.SYNTHETIC_KNOWN):
            raise ValueError("synthetic_known items belong in the sanity split, and only they")
        if is_sanity and self.provenance is not Provenance.SYNTHETIC:
            raise ValueError("sanity items must have provenance synthetic")
        if self.label_quality is LabelQuality.HUMAN:
            if is_sanity or self.source_url is not None:
                raise ValueError("human items are dev or held_out and carry no source_url")
        elif self.provenance is Provenance.PUBLIC and self.source_url is None:
            raise ValueError("public items must name their source_url")
        return self


class ModelRef(BaseModel):
    """A labelling or adjudicating model, pinned by id, family and prompt hash."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model_id: str = Field(min_length=1)
    family: str = Field(min_length=1)
    prompt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class GoldenManifest(BaseModel):
    """Frozen-set record: hash, rubric version, models, agreement (TEST_STRATEGY 5.2 step 6)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    stage: str = Field(min_length=1)
    set_version: int = Field(ge=1)
    rubric_version: str = Field(min_length=1)
    golden_file: str = Field(pattern=r"^golden(\.v\d+)?\.jsonl$")
    golden_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    frozen_on: date
    labellers: list[ModelRef] = Field(min_length=2)
    adjudicator: ModelRef
    kappa: float = Field(ge=-1, le=1)
    pabak: float = Field(ge=-1, le=1)
    dropped_low_confidence: int = Field(ge=0)

    @model_validator(mode="after")
    def _independent_labellers(self) -> Self:
        families = [m.family for m in self.labellers]
        ids = [m.model_id for m in self.labellers]
        if len(set(families)) != len(families) or len(set(ids)) != len(ids):
            raise ValueError("labellers must be different models from different family values")
        return self


def find_golden_sets(root: Path) -> list[Path]:
    """Stage folders under `root` that hold a golden set (a manifest or a golden*.jsonl)."""
    if not root.is_dir():
        return []
    return sorted(
        d
        for d in root.iterdir()
        if d.is_dir()
        and d.name not in OWN_LAYOUT_DIRS
        and ((d / MANIFEST_NAME).exists() or any(d.glob("golden*.jsonl")))
    )


def _read_text(path: Path) -> str | None:
    if path.stat().st_size > MAX_FILE_BYTES:
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def _pii_categories(text: str, *, allow_canaries: bool = False) -> dict[str, int]:
    first = strip_pii(mask_synthetic_canaries(text) if allow_canaries else text)
    second = strip_names(first.text)
    merged = dict(first.counts)
    for category, amount in second.counts.items():
        merged[category] = merged.get(category, 0) + amount
    return merged


def _in_dirs(path: Path, root: Path, names: frozenset[str]) -> bool:
    return bool(names & {root.name, *path.relative_to(root).parts[:-1]})


def _scan_file(path: Path, root: Path) -> list[str]:
    rel = path.relative_to(root).as_posix()
    text = _read_text(path)
    if text is None:
        return [f"{rel}: larger than {MAX_FILE_BYTES} bytes, not checked"]
    problems: list[str] = []
    found = _pii_categories(text, allow_canaries=_in_dirs(path, root, CANARY_DIRS))
    if found:
        problems.append(f"{rel}: PII patterns found ({', '.join(sorted(found))})")
    if path.name in _PHRASE_DOCS and not _in_dirs(path, root, frozenset({HUMAN_DIR})):
        for number, line in enumerate(text.splitlines(), start=1):
            if _MISLABEL.search(line) and not _NEGATION.search(line):
                problems.append(
                    f"{rel}:{number}: call the set silver (AI-labelled), not gold or human-labelled"
                )
    return problems


def scan_directory(root: Path) -> list[str]:
    """PII, wording and file-type checks for every file under `root` (all text files)."""
    if not root.is_dir():
        return []
    problems: list[str] = []
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        suffix = path.suffix.lower()
        if suffix in BINARY_SUFFIXES and _in_dirs(path, root, BINARY_DIRS):
            continue  # text of PDF/DOCX fixtures is checked by the owning set's test
        if suffix not in TEXT_SUFFIXES:
            problems.append(f"{path.relative_to(root).as_posix()}: unexpected file type")
            continue
        problems.extend(_scan_file(path, root))
    return problems


def _describe(rel: str, number: int, exc: ValidationError) -> list[str]:
    return [
        f"{rel}:{number}: {'.'.join(str(p) for p in err['loc']) or 'item'}: {err['msg']}"
        for err in exc.errors(include_input=False, include_url=False)
    ]


def _load_items(
    path: Path, root: Path
) -> tuple[list[GoldenItem], list[tuple[int, str]], list[str]]:
    """Parse a jsonl file. Returns (items, (line, item_id) pairs, problems)."""
    rel = path.relative_to(root).as_posix()
    items: list[GoldenItem] = []
    ids: list[tuple[int, str]] = []
    problems: list[str] = []
    text = _read_text(path) or ""
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = GoldenItem.model_validate(json.loads(line))
        except json.JSONDecodeError:
            problems.append(f"{rel}:{number}: invalid JSON")
        except ValidationError as exc:
            problems.extend(_describe(rel, number, exc))
        else:
            items.append(item)
            ids.append((number, item.item_id))
    return items, ids, problems


def _check_manifest(root: Path) -> tuple[GoldenManifest | None, list[str]]:
    path = root / MANIFEST_NAME
    if not path.is_file():
        return None, [f"{MANIFEST_NAME}: missing"]
    try:
        manifest = GoldenManifest.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as exc:
        return None, _describe(MANIFEST_NAME, 0, exc)
    except ValueError:
        return None, [f"{MANIFEST_NAME}: invalid JSON"]
    problems = []
    if manifest.kappa < KAPPA_FLOOR:
        problems.append(
            f"{MANIFEST_NAME}: kappa {manifest.kappa} is below {KAPPA_FLOOR}; "
            "refine the rubric before freezing"
        )
    return manifest, problems


def _check_golden_file(root: Path, manifest: GoldenManifest) -> tuple[list[GoldenItem], list[str]]:
    path = root / manifest.golden_file
    if not path.is_file():
        return [], [f"{manifest.golden_file}: missing"]
    problems: list[str] = []
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest.golden_sha256:
        problems.append(
            f"{manifest.golden_file}: sha256 differs from the manifest "
            "(frozen sets are never edited)"
        )
    items, _, errors = _load_items(path, root)
    problems.extend(errors)
    problems.extend(
        f"{manifest.golden_file}: item {i.item_id} is human; human labels belong only under "
        f"docs/evals/{HUMAN_DIR}/"
        if i.label_quality is LabelQuality.HUMAN
        else f"{manifest.golden_file}: item {i.item_id} is synthetic_known; it belongs in sanity/"
        for i in items
        if i.label_quality is not LabelQuality.SILVER_AI
    )
    if not items:
        problems.append(f"{manifest.golden_file}: no valid items")
    return items, problems


def _check_sanity(root: Path) -> tuple[list[GoldenItem], list[str]]:
    files = sorted((root / SANITY_DIR).glob("*.jsonl")) if (root / SANITY_DIR).is_dir() else []
    if not files:
        return [], [f"{SANITY_DIR}/: a synthetic sanity subset (*.jsonl) is required"]
    items: list[GoldenItem] = []
    problems: list[str] = []
    for path in files:
        found, _, errors = _load_items(path, root)
        items.extend(found)
        problems.extend(errors)
    if not items:
        problems.append(f"{SANITY_DIR}/: no valid items")
    return items, problems


def is_human_dir(path: Path) -> bool:
    """True when `path` is `docs/evals/human` or below it."""
    parts = path.parts
    return any(parts[i] == "evals" and parts[i + 1] == HUMAN_DIR for i in range(len(parts) - 1))


def check_human_items(items: list[GoldenItem], root: Path) -> list[str]:
    """Violations of the human-label rules for `items` that live in `root` (SPEC-005 FR-6).

    `human` is accepted only under docs/evals/human/, and an item holds ids, hashes and labels,
    never posting text.
    """
    problems: list[str] = []
    for item in items:
        if item.label_quality is not LabelQuality.HUMAN:
            problems.append(f"item {item.item_id}: only human items are checked here")
            continue
        if not is_human_dir(root):
            problems.append(f"item {item.item_id}: human labels belong only under docs/evals/human")
        if HUMAN_TEXT_KEYS & {key.lower() for key in item.input}:
            problems.append(f"item {item.item_id}: holds posting text; keep ids and hashes only")
    return problems


def _duplicates(items: list[GoldenItem]) -> list[str]:
    counts = Counter(item.item_id for item in items)
    return [f"duplicate item_id {item_id}" for item_id, n in sorted(counts.items()) if n > 1]


def check_golden_set(root: Path) -> list[str]:
    """All schema and hygiene violations of the golden set in `root`; empty means it passes."""
    problems = [
        f"{name}: missing" for name in ("README.md", "rubric.md") if not (root / name).is_file()
    ]
    manifest, manifest_problems = _check_manifest(root)
    problems.extend(manifest_problems)
    silver: list[GoldenItem] = []
    if manifest is not None:
        silver, golden_problems = _check_golden_file(root, manifest)
        problems.extend(golden_problems)
    sanity, sanity_problems = _check_sanity(root)
    problems.extend(sanity_problems)
    problems.extend(_duplicates([*silver, *sanity]))
    problems.extend(scan_directory(root))
    return problems
