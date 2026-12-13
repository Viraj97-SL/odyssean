"""Explicit, checksum-pinned model download (C33, NFR-3, NFR-2, T-39).

Nothing here runs unless the user invokes `odyssean privacy models fetch`; no other code path
imports a transport or opens a connection, so a model that is missing is reported, never fetched.
The shipped `models_manifest.json` pins each model's revision, licence, weight format, source
URL and per-file SHA-256 (the same idea as `reference.loader.verify_integrity`). A download goes
to a staging directory, is verified by `verify_model_dir`, and only then moved into
`<data_dir>/models/<model>/` next to the manifest it was verified against. A mismatch deletes the
staging directory and installs nothing. The licence field is required so the licence gate (C86)
can refuse non-permissive models.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path, PurePosixPath
from typing import Final, Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from odyssean.config.settings import Settings
from odyssean.privacy.model_manifest import (
    ModelFile,
    ModelIntegrityError,
    ModelManifest,
    verify_model_dir,
)

MODELS_DIRNAME: Final = "models"
INSTALLED_MANIFEST: Final = "manifest.json"
CATALOGUE_PATH: Final = Path(__file__).with_name("models_manifest.json")
DOWNLOAD_TIMEOUT_S: Final = 60.0
_CHUNK: Final = 1 << 20
_MODEL_ID: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)?$")


class ModelFetchError(Exception):
    """A fetch request that is refused before any download (bad manifest entry or URL)."""


class FetchFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class FetchEntry(BaseModel):
    """One downloadable model. `licence` has no default: an entry without one is invalid."""

    model_config = ConfigDict(frozen=True)

    model_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    licence: str = Field(min_length=1)
    weights_format: Literal["safetensors", "pickle"]
    base_url: str = Field(min_length=1)  # files are fetched from `<base_url>/<file name>`
    files: list[FetchFile] = Field(min_length=1)


class FetchCatalogue(BaseModel):
    model_config = ConfigDict(frozen=True)

    models: list[FetchEntry]


class InstalledModel(BaseModel):
    """A model directory that exists locally and still matches its pinned manifest."""

    model_config = ConfigDict(frozen=True)

    model_id: str
    revision: str
    licence: str
    weights_format: Literal["safetensors", "pickle"]
    path: Path


class Transport(Protocol):
    """Fetches one URL into a file. The only thing in this package that may use the network."""

    def download(self, url: str, destination: Path) -> None: ...


class HttpxTransport:
    """HTTPS-only streaming download."""

    def download(self, url: str, destination: Path) -> None:
        if not url.startswith("https://"):
            raise ModelFetchError("model downloads must use https")
        with (
            httpx.Client(follow_redirects=True, timeout=DOWNLOAD_TIMEOUT_S) as client,
            client.stream("GET", url) as response,
        ):
            response.raise_for_status()
            with destination.open("wb") as handle:
                for chunk in response.iter_bytes(_CHUNK):
                    handle.write(chunk)


def load_catalogue(path: Path = CATALOGUE_PATH) -> FetchCatalogue:
    """Read and validate the pinned manifest."""
    try:
        return FetchCatalogue.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as exc:
        raise ModelFetchError(f"cannot read the model manifest: {exc}") from exc


def models_root(settings: Settings) -> Path:
    return settings.data_dir / MODELS_DIRNAME


def _slug(model_id: str) -> str:
    return model_id.replace("/", "__")


def _check_entry(entry: FetchEntry) -> None:
    if not _MODEL_ID.match(entry.model_id):
        raise ModelFetchError("model id has characters that are not allowed")
    if not entry.base_url.startswith("https://"):
        raise ModelFetchError("model downloads must use https")
    for file in entry.files:
        path = PurePosixPath(file.name)
        if path.is_absolute() or ".." in path.parts or "\\" in file.name:
            raise ModelFetchError(f"{file.name}: file name leaves the model directory")


def _manifest_of(entry: FetchEntry) -> ModelManifest:
    return ModelManifest(
        model_id=entry.model_id,
        revision=entry.revision,
        licence=entry.licence,
        weights_format=entry.weights_format,
        files=[ModelFile(name=f.name, sha256=f.sha256) for f in entry.files],
    )


def fetch_model(
    settings: Settings, entry: FetchEntry, *, transport: Transport | None = None
) -> InstalledModel:
    """Download `entry`, verify every file against its pinned hash and install it atomically."""
    _check_entry(entry)
    manifest = _manifest_of(entry)
    root = models_root(settings)
    root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".partial-", dir=root))
    try:
        client = transport or HttpxTransport()
        for file in entry.files:
            target = staging / file.name
            target.parent.mkdir(parents=True, exist_ok=True)
            client.download(f"{entry.base_url.rstrip('/')}/{file.name}", target)
        verify_model_dir(staging, manifest)
        (staging / INSTALLED_MANIFEST).write_text(manifest.model_dump_json(), encoding="utf-8")
        final = root / _slug(entry.model_id)
        if final.exists():
            shutil.rmtree(final)
        staging.replace(final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return _installed(final, manifest)


def _installed(directory: Path, manifest: ModelManifest) -> InstalledModel:
    return InstalledModel(
        model_id=manifest.model_id,
        revision=manifest.revision,
        licence=manifest.licence,
        weights_format=manifest.weights_format,
        path=directory,
    )


def installed_models(settings: Settings) -> tuple[InstalledModel, ...]:
    """Models present and still matching their manifest. Local reads only; never downloads."""
    root = models_root(settings)
    if not root.is_dir():
        return ()
    found: list[InstalledModel] = []
    for directory in sorted(p for p in root.iterdir() if p.is_dir() and p.name[0] != "."):
        try:
            manifest = ModelManifest.model_validate_json(
                (directory / INSTALLED_MANIFEST).read_text(encoding="utf-8")
            )
            verify_model_dir(directory, manifest)
        except (OSError, ValidationError, ModelIntegrityError):
            continue  # a damaged or foreign directory is not an installed model
        found.append(_installed(directory, manifest))
    return tuple(found)
