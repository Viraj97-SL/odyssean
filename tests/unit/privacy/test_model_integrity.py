"""T-39, C32: a model directory is used only if every file matches its pinned checksum."""

import hashlib
from pathlib import Path
from typing import Literal

import pytest
from pydantic import ValidationError

from odyssean.privacy.model_manifest import (
    ModelFile,
    ModelIntegrityError,
    ModelManifest,
    verify_model_dir,
)


def _manifest(
    directory: Path,
    files: dict[str, bytes],
    weights_format: Literal["safetensors", "pickle"] = "safetensors",
) -> ModelManifest:
    for name, data in files.items():
        (directory / name).write_bytes(data)
    return ModelManifest(
        model_id="synthetic/model",
        revision="r1",
        licence="Apache-2.0",
        weights_format=weights_format,
        files=[ModelFile(name=n, sha256=hashlib.sha256(d).hexdigest()) for n, d in files.items()],
    )


def test_matching_files_pass(tmp_path: Path) -> None:
    verify_model_dir(tmp_path, _manifest(tmp_path, {"config.json": b"{}", "m.safetensors": b"w"}))


def test_checksum_mismatch_refuses(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path, {"config.json": b"{}", "m.safetensors": b"w"})
    (tmp_path / "m.safetensors").write_bytes(b"tampered")
    with pytest.raises(ModelIntegrityError, match=r"m\.safetensors"):
        verify_model_dir(tmp_path, manifest)


def test_missing_file_refuses(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path, {"config.json": b"{}"})
    (tmp_path / "config.json").unlink()
    with pytest.raises(ModelIntegrityError, match=r"config\.json"):
        verify_model_dir(tmp_path, manifest)


def test_unlisted_pickle_file_refuses(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path, {"config.json": b"{}"})
    (tmp_path / "extra.bin").write_bytes(b"pickle")
    with pytest.raises(ModelIntegrityError, match=r"extra\.bin"):
        verify_model_dir(tmp_path, manifest)


def test_path_traversal_in_manifest_refuses(tmp_path: Path) -> None:
    inner = tmp_path / "model"
    inner.mkdir()
    (tmp_path / "secret.txt").write_bytes(b"x")
    manifest = ModelManifest(
        model_id="m",
        revision="r",
        licence="MIT",
        weights_format="safetensors",
        files=[ModelFile(name="../secret.txt", sha256=hashlib.sha256(b"x").hexdigest())],
    )
    with pytest.raises(ModelIntegrityError):
        verify_model_dir(inner, manifest)


def test_manifest_requires_licence_field() -> None:
    with pytest.raises(ValidationError, match="licence"):
        ModelManifest.model_validate(
            {"model_id": "m", "revision": "r", "weights_format": "safetensors", "files": []}
        )
