"""Labelling agreement and the golden-set manifest writer (FR-34, FR-35, EXP-016).

Cohen's kappa and PABAK (prevalence-adjusted bias-adjusted kappa) compare two labellers on the
same items. Both are reported because kappa collapses when one class is rare (the labellers can
agree on 95 of 100 items and still score near zero), while PABAK depends only on observed
agreement and the number of categories. Neither measures accuracy: errors both models share are
invisible to agreement (TEST_STRATEGY 5.2), which is why the synthetic sanity subset is reported
next to them.

Conventions: when both labellers use one single label throughout, expected agreement is 1 and
kappa is undefined; it is returned as 1.0 because agreement is total. PABAK uses the categories
actually seen, or the declared ones when the label space is larger than what a small sample shows.

`write_manifest` records what a frozen set needs (file hash, rubric version, labeller and
adjudicator ids with prompt hashes, kappa, PABAK, dropped count). It refuses a kappa below the
floor, a missing prompt, and any attempt to rewrite the manifest of a golden file already frozen.
"""

from __future__ import annotations

import hashlib
from collections.abc import Hashable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from odyssean.domain.errors import OdysseanError
from odyssean.metrics.golden import KAPPA_FLOOR, MANIFEST_NAME, GoldenManifest, ModelRef


class ManifestWriteError(OdysseanError):
    """The manifest cannot be written: missing file or prompt, low kappa, or a frozen set."""


class Agreement(BaseModel):
    """Agreement of two labellers on `n` shared items."""

    model_config = ConfigDict(frozen=True)

    n: int = Field(ge=1)
    categories: int = Field(ge=1)
    observed: float
    kappa: float
    pabak: float


class ModelSpec(BaseModel):
    """A labeller or adjudicator before its prompt hash is known."""

    model_config = ConfigDict(frozen=True)

    model_id: str = Field(min_length=1)
    family: str = Field(min_length=1)


_MIN_CATEGORIES: Final = 2


def _checked(first: Sequence[Hashable], second: Sequence[Hashable]) -> None:
    if len(first) != len(second):
        raise ValueError("both labellers must label the same items (same length)")
    if not first:
        raise ValueError("agreement needs at least one item")


def _observed(first: Sequence[Hashable], second: Sequence[Hashable]) -> float:
    return sum(a == b for a, b in zip(first, second, strict=True)) / len(first)


def cohens_kappa(first: Sequence[Hashable], second: Sequence[Hashable]) -> float:
    """Cohen's kappa; 1.0 when both labellers use one single label throughout."""
    _checked(first, second)
    n = len(first)
    observed = _observed(first, second)
    expected = sum((first.count(c) / n) * (second.count(c) / n) for c in set(first) | set(second))
    if expected >= 1.0:
        return 1.0
    return (observed - expected) / (1.0 - expected)


def pabak(
    first: Sequence[Hashable],
    second: Sequence[Hashable],
    *,
    categories: Sequence[Hashable] | None = None,
) -> float:
    """PABAK = (k * po - 1) / (k - 1) for k categories; k from `categories` or what was seen."""
    _checked(first, second)
    seen = set(first) | set(second)
    if categories is not None:
        declared = set(categories)
        if len(declared) < _MIN_CATEGORIES or not seen <= declared:
            raise ValueError("categories must list at least two labels and cover every label used")
        count = len(declared)
    else:
        count = len(seen)
    if count == 1:
        return 1.0
    return (count * _observed(first, second) - 1.0) / (count - 1.0)


def agreement(
    first: Sequence[Hashable],
    second: Sequence[Hashable],
    *,
    categories: Sequence[Hashable] | None = None,
) -> Agreement:
    """Observed agreement, kappa and PABAK in one record."""
    _checked(first, second)
    count = len(set(categories)) if categories is not None else len(set(first) | set(second))
    return Agreement(
        n=len(first),
        categories=count,
        observed=_observed(first, second),
        kappa=cohens_kappa(first, second),
        pabak=pabak(first, second, categories=categories),
    )


def agreement_by_id(
    first: Mapping[str, Hashable],
    second: Mapping[str, Hashable],
    *,
    categories: Sequence[Hashable] | None = None,
) -> Agreement:
    """Agreement on the item ids both labellers labelled; the others are ignored."""
    shared = sorted(first.keys() & second.keys())
    if not shared:
        raise ValueError("the labellers have no items in common")
    return agreement([first[i] for i in shared], [second[i] for i in shared], categories=categories)


def prompt_sha256(prompt: str) -> str:
    """SHA-256 of the prompt text (UTF-8), as recorded in the manifest."""
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def _model_ref(spec: ModelSpec, prompts: Mapping[str, str]) -> ModelRef:
    if spec.model_id not in prompts:
        raise ManifestWriteError(f"no prompt given for {spec.model_id}; its hash is required")
    return ModelRef(
        model_id=spec.model_id,
        family=spec.family,
        prompt_sha256=prompt_sha256(prompts[spec.model_id]),
    )


def _check_writable(root: Path, golden_file: str, kappa: float) -> Path:
    golden = root / golden_file
    if not golden.is_file():
        raise ManifestWriteError(f"golden file {golden_file} not found in {root.name}")
    if kappa < KAPPA_FLOOR:
        raise ManifestWriteError(f"kappa {kappa} is below {KAPPA_FLOOR}; refine the rubric first")
    existing = root / MANIFEST_NAME
    if existing.is_file():
        try:
            frozen = GoldenManifest.model_validate_json(existing.read_text(encoding="utf-8"))
        except ValueError:
            frozen = None
        if frozen is None or frozen.golden_file == golden_file:
            raise ManifestWriteError(
                f"{golden_file} is already frozen; a changed set needs a new versioned file"
            )
    return golden


def write_manifest(
    root: Path,
    *,
    stage: str,
    golden_file: str,
    rubric_version: str,
    set_version: int,
    labellers: Sequence[ModelSpec],
    adjudicator: ModelSpec,
    prompts: Mapping[str, str],
    kappa: float,
    pabak: float,
    dropped_low_confidence: int,
    frozen_on: date,
) -> GoldenManifest:
    """Freeze a golden set: hash the file, record models, prompts and agreement, write JSON."""
    golden = _check_writable(root, golden_file, kappa)
    manifest = GoldenManifest(
        stage=stage,
        set_version=set_version,
        rubric_version=rubric_version,
        golden_file=golden_file,
        golden_sha256=hashlib.sha256(golden.read_bytes()).hexdigest(),
        frozen_on=frozen_on,
        labellers=[_model_ref(m, prompts) for m in labellers],
        adjudicator=_model_ref(adjudicator, prompts),
        kappa=kappa,
        pabak=pabak,
        dropped_low_confidence=dropped_low_confidence,
    )
    (root / MANIFEST_NAME).write_text(
        manifest.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return manifest
