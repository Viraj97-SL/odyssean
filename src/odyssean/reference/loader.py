"""Loaders for the bundled reference data (FR-12).

The extracts live in `odyssean/reference/data/`; `manifest.json` records the version, source,
licence, attribution and SHA-256 of every file, and `verify_integrity` checks them. Rebuild the
extracts with `scripts/fetch_reference_data.py`.
"""

from __future__ import annotations

import csv
import hashlib
from collections.abc import Iterable
from datetime import date
from importlib.resources import files
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from odyssean.domain.errors import OdysseanError

DATA_DIR: Final = Path(str(files("odyssean.reference").joinpath("data")))
MANIFEST_NAME: Final = "manifest.json"
LIST_SEPARATOR: Final = "|"
ESCO_RELATION_TYPES: Final = (
    "broaderSkill",
    "narrowerSkill",
    "hasEssentialSkill",
    "hasOptionalSkill",
    "isEssentialForSkill",
    "isOptionalForSkill",
)


class ReferenceDataError(OdysseanError):
    """Bundled reference data is missing, altered or unknown."""


class FileInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rows: int = Field(ge=0)


class DatasetInfo(BaseModel):
    """Provenance of one bundled dataset."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    title: str
    version: str
    source_url: str
    retrieved_on: date
    licence: str
    licence_url: str
    attribution: str
    modification_notice: str
    notes: str = ""
    files: dict[str, FileInfo]


class Manifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    datasets: list[DatasetInfo]


class EscoSkill(BaseModel):
    model_config = ConfigDict(frozen=True)

    uri: str
    preferred_label: str
    alt_labels: tuple[str, ...]
    skill_type: str


class EscoRelation(BaseModel):
    """A skill-to-skill link from ESCO (FR-24); the target may lie outside the extract."""

    model_config = ConfigDict(frozen=True)

    source_uri: str
    relation: str
    target_uri: str
    target_label: str


class OnetOccupation(BaseModel):
    model_config = ConfigDict(frozen=True)

    soc_code: str
    title: str


class OnetTechnology(BaseModel):
    model_config = ConfigDict(frozen=True)

    example: str
    categories: tuple[str, ...]
    hot_technology: bool
    in_demand: bool
    occupation_count: int


def load_manifest(data_dir: Path = DATA_DIR) -> Manifest:
    """Read and validate the manifest."""
    path = data_dir / MANIFEST_NAME
    try:
        return Manifest.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReferenceDataError(f"cannot read {MANIFEST_NAME}: {exc}") from exc


def verify_integrity(data_dir: Path = DATA_DIR) -> None:
    """Raise ReferenceDataError if any bundled file is missing or differs from the manifest."""
    for dataset in load_manifest(data_dir).datasets:
        for name, info in dataset.files.items():
            try:
                digest = hashlib.sha256((data_dir / name).read_bytes()).hexdigest()
            except OSError as exc:
                raise ReferenceDataError(f"{name}: cannot read file") from exc
            if digest != info.sha256:
                raise ReferenceDataError(f"{name}: checksum differs from the manifest")


def attribution_footer(names: Iterable[str], data_dir: Path = DATA_DIR) -> str:
    """Attribution text for the datasets used, for the snapshot footer (AC-12)."""
    by_name = {d.name: d for d in load_manifest(data_dir).datasets}
    lines: list[str] = []
    for name in sorted(set(names)):
        if name not in by_name:
            raise ReferenceDataError(f"unknown reference dataset: {name}")
        dataset = by_name[name]
        lines.append(f"{dataset.attribution} {dataset.modification_notice}")
    return "\n".join(lines)


def _rows(name: str, data_dir: Path) -> list[dict[str, str]]:
    try:
        with (data_dir / name).open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))
    except OSError as exc:
        raise ReferenceDataError(f"{name}: cannot read file") from exc


def _split(value: str) -> tuple[str, ...]:
    return tuple(part for part in value.split(LIST_SEPARATOR) if part)


def esco_skills(data_dir: Path = DATA_DIR) -> list[EscoSkill]:
    return [
        EscoSkill(
            uri=r["uri"],
            preferred_label=r["preferred_label"],
            alt_labels=_split(r["alt_labels"]),
            skill_type=r["skill_type"],
        )
        for r in _rows("esco_skills.csv", data_dir)
    ]


def esco_relations(data_dir: Path = DATA_DIR) -> list[EscoRelation]:
    rows = [EscoRelation(**r) for r in _rows("esco_relations.csv", data_dir)]
    unknown = {r.relation for r in rows} - set(ESCO_RELATION_TYPES)
    if unknown:
        raise ReferenceDataError(f"esco_relations.csv: unknown relation {sorted(unknown)[0]!r}")
    return rows


def onet_occupations(data_dir: Path = DATA_DIR) -> list[OnetOccupation]:
    return [OnetOccupation(**r) for r in _rows("onet_occupations.csv", data_dir)]


def onet_software(data_dir: Path = DATA_DIR) -> list[OnetTechnology]:
    return [
        OnetTechnology(
            example=r["example"],
            categories=_split(r["categories"]),
            hot_technology=r["hot_technology"] == "Y",
            in_demand=r["in_demand"] == "Y",
            occupation_count=int(r["occupation_count"]),
        )
        for r in _rows("onet_software.csv", data_dir)
    ]
