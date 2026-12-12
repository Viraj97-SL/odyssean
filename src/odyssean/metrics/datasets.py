"""Load the sanity and frozen silver sets the harness scores (FR-34, FR-35).

A directory under the golden root is a stage (`dedup`, `attributes`, `skills`, ...). Its
`sanity/*.jsonl` files are the synthetic subset; a manifest plus the golden file it names is a
frozen silver set. A silver set is only scored when its file hash equals the manifest's, so an
edited "frozen" set is skipped with a note rather than trusted. Every set gets a snapshot id: the
SHA-256 of its file names and file hashes.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import ValidationError

from odyssean.metrics.baseline_models import AgreementRow, DatasetInfo, DatasetKind
from odyssean.metrics.golden import (
    MANIFEST_NAME,
    SANITY_DIR,
    GoldenItem,
    GoldenManifest,
    find_golden_sets,
)

MAX_BYTES: Final = 20 * 1024 * 1024


@dataclass(frozen=True)
class LoadedSet:
    """A scored set: what it is and its items."""

    info: DatasetInfo
    items: tuple[GoldenItem, ...]

    @property
    def stage(self) -> str:
        return self.info.stage

    @property
    def kind(self) -> DatasetKind:
        return self.info.kind


@dataclass(frozen=True)
class LoadedSets:
    sets: tuple[LoadedSet, ...]
    agreement: tuple[AgreementRow, ...]
    notes: tuple[str, ...]

    def find(self, stage: str, kind: DatasetKind) -> LoadedSet | None:
        return next((s for s in self.sets if s.stage == stage and s.kind == kind), None)


def snapshot_id(files: list[tuple[str, bytes]]) -> str:
    """Stable id of a set of files: names and content hashes, order-independent."""
    digest = hashlib.sha256()
    for name, content in sorted(files):
        digest.update(f"{name}\0{hashlib.sha256(content).hexdigest()}\n".encode())
    return f"sha256:{digest.hexdigest()}"


def _parse(files: list[tuple[str, bytes]], notes: list[str]) -> list[GoldenItem]:
    items: list[GoldenItem] = []
    for name, content in sorted(files):
        for number, line in enumerate(content.decode("utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                items.append(GoldenItem.model_validate_json(line))
            except ValidationError:
                notes.append(f"{name}:{number}: not a valid golden item, skipped")
    return items


def _read(paths: list[Path], root: Path, notes: list[str]) -> list[tuple[str, bytes]]:
    files: list[tuple[str, bytes]] = []
    for path in paths:
        name = path.relative_to(root).as_posix()
        if path.stat().st_size > MAX_BYTES:
            notes.append(f"{name}: larger than {MAX_BYTES} bytes, skipped")
            continue
        files.append((name, path.read_bytes()))
    return files


def _loaded(
    stage: str, kind: DatasetKind, files: list[tuple[str, bytes]], notes: list[str]
) -> LoadedSet | None:
    items = _parse(files, notes)
    if not items:
        return None
    info = DatasetInfo(
        name=f"{kind}:{stage}",
        kind=kind,
        stage=stage,
        snapshot_id=snapshot_id(files),
        items=len(items),
    )
    return LoadedSet(info, tuple(items))


def _sanity_set(stage_dir: Path, root: Path, notes: list[str]) -> LoadedSet | None:
    folder = stage_dir / SANITY_DIR
    if not folder.is_dir():
        return None
    files = _read(sorted(folder.glob("*.jsonl")), root, notes)
    return _loaded(stage_dir.name, "sanity", files, notes)


def _silver_set(
    stage_dir: Path, root: Path, notes: list[str]
) -> tuple[LoadedSet, AgreementRow] | None:
    stage = stage_dir.name
    manifest_path = stage_dir / MANIFEST_NAME
    if not manifest_path.is_file():
        notes.append(f"{stage}: golden file without a manifest, not scored")
        return None
    try:
        manifest = GoldenManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    except ValueError:
        notes.append(f"{stage}: manifest is invalid, set not scored")
        return None
    golden = stage_dir / manifest.golden_file
    files = _read([golden], root, notes) if golden.is_file() else []
    if not files or hashlib.sha256(files[0][1]).hexdigest() != manifest.golden_sha256:
        notes.append(f"{stage}: golden file sha256 differs from the manifest, set not scored")
        return None
    loaded = _loaded(stage, "silver", files, notes)
    if loaded is None:
        return None
    row = AgreementRow(
        stage=manifest.stage,
        set_version=manifest.set_version,
        kappa=manifest.kappa,
        pabak=manifest.pabak,
        dropped_low_confidence=manifest.dropped_low_confidence,
        labellers=[m.model_id for m in manifest.labellers],
        adjudicator=manifest.adjudicator.model_id,
    )
    return loaded, row


def load_sets(root: Path) -> LoadedSets:
    """Every sanity subset and every intact frozen silver set under `root`."""
    if not root.is_dir():
        raise FileNotFoundError(f"golden-set directory not found: {root.name}")
    notes: list[str] = []
    sets: list[LoadedSet] = []
    agreement: list[AgreementRow] = []
    for stage_dir in sorted(d for d in root.iterdir() if d.is_dir()):
        sanity = _sanity_set(stage_dir, root, notes)
        if sanity is not None:
            sets.append(sanity)
    for stage_dir in find_golden_sets(root):
        found = _silver_set(stage_dir, root, notes)
        if found is not None:
            sets.append(found[0])
            agreement.append(found[1])
    return LoadedSets(tuple(sets), tuple(agreement), tuple(notes))
