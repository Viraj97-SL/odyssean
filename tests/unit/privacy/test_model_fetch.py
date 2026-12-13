"""NFR-3, NFR-2, T-39, C33: model downloads are explicit, checksum-pinned and never silent."""

import hashlib
import json
import socket
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.config.settings import Settings
from odyssean.privacy.model_fetch import (
    FetchCatalogue,
    FetchEntry,
    FetchFile,
    ModelFetchError,
    fetch_model,
    installed_models,
    load_catalogue,
)
from odyssean.privacy.model_manifest import ModelIntegrityError
from odyssean.services import privacy as privacy_service

WEIGHTS = b"synthetic weights"
CONFIG = b"{}"


def _entry(**changes: Any) -> FetchEntry:
    values: dict[str, Any] = {
        "model_id": "synthetic/ner",
        "revision": "r1",
        "licence": "Apache-2.0",
        "weights_format": "safetensors",
        "base_url": "https://models.example.test/synthetic/ner/r1",
        "files": [
            FetchFile(name="config.json", sha256=hashlib.sha256(CONFIG).hexdigest()),
            FetchFile(name="model.safetensors", sha256=hashlib.sha256(WEIGHTS).hexdigest()),
        ],
    }
    return FetchEntry(**{**values, **changes})


class _StubTransport:
    """Writes canned bytes; records the URLs asked for. Never opens a socket."""

    def __init__(self, payloads: dict[str, bytes]) -> None:
        self.payloads = payloads
        self.urls: list[str] = []

    def download(self, url: str, destination: Path) -> None:
        self.urls.append(url)
        destination.write_bytes(self.payloads[url.rsplit("/", 1)[-1]])


def _block_sockets(monkeypatch: pytest.MonkeyPatch) -> None:
    def _no_network(*_a: Any, **_k: Any) -> None:
        raise AssertionError("network access attempted")

    for name in ("socket", "create_connection", "getaddrinfo"):
        monkeypatch.setattr(socket, name, _no_network)


def test_manifest_requires_licence_field() -> None:
    """Every manifest entry names its licence (feeds the licence gate, C86)."""
    base = json.loads(_entry().model_dump_json())
    base.pop("licence")
    with pytest.raises(ValidationError, match="licence"):
        FetchEntry.model_validate(base)
    base["licence"] = ""
    with pytest.raises(ValidationError):
        FetchEntry.model_validate(base)
    with pytest.raises(ValidationError, match="licence"):
        FetchCatalogue.model_validate({"models": [{**base, "licence": None}]})


def test_shipped_catalogue_entries_all_carry_a_licence() -> None:
    for entry in load_catalogue().models:
        assert entry.licence


def test_no_download_at_runtime_with_sockets_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NFR-3: status, preview and model discovery never fetch; only `fetch_model` may."""
    config = Settings(_env_file=None, data_dir=tmp_path / "data")
    _block_sockets(monkeypatch)
    assert installed_models(config) == ()
    status = privacy_service.privacy_status(config)
    assert status.models == ()
    assert not (config.data_dir / "models").exists()  # nothing was created or downloaded

    stub = _StubTransport({"config.json": CONFIG, "model.safetensors": WEIGHTS})
    fetch_model(config, _entry(), transport=stub)  # the explicit action, stubbed transport
    assert len(stub.urls) == 2
    (model,) = installed_models(config)
    assert (model.model_id, model.revision, model.licence) == ("synthetic/ner", "r1", "Apache-2.0")
    assert privacy_service.privacy_status(config).models == (model,)


def test_fetch_refuses_a_checksum_mismatch_and_leaves_nothing(tmp_path: Path) -> None:
    """T-39: a download that differs from the pinned hash is discarded, not installed."""
    config = Settings(_env_file=None, data_dir=tmp_path / "data")
    stub = _StubTransport({"config.json": CONFIG, "model.safetensors": b"tampered"})
    with pytest.raises(ModelIntegrityError):
        fetch_model(config, _entry(), transport=stub)
    assert installed_models(config) == ()
    models = config.data_dir / "models"
    assert not models.exists() or not any(models.iterdir())


def test_fetch_refuses_unsafe_names_and_non_https(tmp_path: Path) -> None:
    config = Settings(_env_file=None, data_dir=tmp_path / "data")
    stub = _StubTransport({})
    with pytest.raises(ModelFetchError):
        fetch_model(config, _entry(base_url="http://models.example.test/x"), transport=stub)
    bad = FetchFile(name="../escape.json", sha256=hashlib.sha256(b"x").hexdigest())
    with pytest.raises(ModelFetchError):
        fetch_model(config, _entry(files=[bad]), transport=stub)
    assert stub.urls == []


def test_installed_model_is_dropped_when_tampered(tmp_path: Path) -> None:
    config = Settings(_env_file=None, data_dir=tmp_path / "data")
    stub = _StubTransport({"config.json": CONFIG, "model.safetensors": WEIGHTS})
    fetch_model(config, _entry(), transport=stub)
    (next((config.data_dir / "models").iterdir()) / "model.safetensors").write_bytes(b"x")
    assert installed_models(config) == ()


def test_cli_fetch_without_a_pinned_model_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")
    _block_sockets(monkeypatch)
    result = CliRunner().invoke(app, ["privacy", "models", "fetch", "no/such-model"])
    assert result.exit_code == 1
    assert "not in the pinned manifest" in result.output
