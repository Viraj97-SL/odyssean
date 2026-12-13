"""Checksum-pinned model manifest and directory verification (T-39, NFR-3).

A model directory is used only when every listed file exists and matches its SHA-256, and no
unlisted file that could carry executable pickle data sits beside them. The licence field is
required so the licence gate (C86) can refuse non-permissive models.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

_CHUNK: Final = 1 << 20
_PICKLE_SUFFIXES: Final = frozenset({".bin", ".pt", ".pth", ".pkl", ".pickle", ".ckpt", ".joblib"})


class ModelIntegrityError(Exception):
    """A model directory differs from its manifest. Carries file names only, never contents."""


class ModelFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ModelManifest(BaseModel):
    """One pinned model: identity, revision, licence, weight format and per-file checksums."""

    model_config = ConfigDict(frozen=True)

    model_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    licence: str = Field(min_length=1)
    weights_format: Literal["safetensors", "pickle"]
    files: list[ModelFile]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _listed_path(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ModelIntegrityError(f"{name}: manifest path leaves the model directory")
    return path


def verify_model_dir(directory: Path, manifest: ModelManifest) -> None:
    """Raise `ModelIntegrityError` unless `directory` is exactly what `manifest` pins."""
    listed: set[Path] = set()
    for entry in manifest.files:
        path = _listed_path(directory, entry.name)
        listed.add(path)
        try:
            digest = _sha256(path)
        except OSError as exc:
            raise ModelIntegrityError(f"{entry.name}: cannot read file") from exc
        if digest != entry.sha256:
            raise ModelIntegrityError(f"{entry.name}: checksum differs from the manifest")
    root = directory.resolve()
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix.lower() in _PICKLE_SUFFIXES and path not in listed:
            raise ModelIntegrityError(f"{path.name}: unlisted file that could carry pickled data")
