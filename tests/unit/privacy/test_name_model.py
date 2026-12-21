"""SPEC-006 FR-13 follow-up, C32, T-39: the installed name model reaches the redaction gate.

The gate fails closed without a name detector. These tests cover the builder that turns two
installed, checksum-verified models (the detector and its tokenizer) into that detector, with
no network: the loader is a stub and every file is synthetic.
"""

import hashlib
from pathlib import Path
from typing import Any

import pytest

from odyssean.config.settings import Settings
from odyssean.privacy.gate import GateBlockedError, RedactionGate
from odyssean.privacy.model_fetch import INSTALLED_MANIFEST, models_root
from odyssean.privacy.model_manifest import ModelFile, ModelManifest
from odyssean.privacy.name_model import (
    NAME_MODEL_ID,
    TOKENIZER_MODEL_ID,
    build_name_detector,
    installed_redactor,
)
from odyssean.profile.models import Identity

FILES: dict[str, dict[str, bytes]] = {
    NAME_MODEL_ID: {"gliner_config.json": b"{}", "model.safetensors": b"synthetic weights"},
    TOKENIZER_MODEL_ID: {"config.json": b"{}", "spm.model": b"synthetic vocabulary"},
}


class _StubModel:
    def predict_entities(self, text: str, labels: list[str], threshold: float) -> list[Any]:
        start = text.find("Ellis Harbour")
        if start < 0:
            return []
        return [{"label": "person", "start": start, "end": start + len("Ellis Harbour")}]


class _StubLoader:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, path: str, **kwargs: Any) -> _StubModel:
        self.calls.append((path, kwargs))
        return _StubModel()


def _install(settings: Settings, model_id: str, revision: str = "rev1") -> Path:
    directory = models_root(settings) / model_id.replace("/", "__")
    directory.mkdir(parents=True)
    files = []
    for name, payload in FILES[model_id].items():
        (directory / name).write_bytes(payload)
        files.append(ModelFile(name=name, sha256=hashlib.sha256(payload).hexdigest()))
    manifest = ModelManifest(
        model_id=model_id,
        revision=revision,
        licence="apache-2.0",
        weights_format="safetensors",
        files=files,
    )
    (directory / INSTALLED_MANIFEST).write_text(manifest.model_dump_json(), encoding="utf-8")
    return directory


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path)


def test_no_detector_when_nothing_is_installed(settings: Settings) -> None:
    """Without the models the builder returns None and the gate still fails closed."""
    assert build_name_detector(settings, loader=_StubLoader()) is None
    redactor = installed_redactor(settings, loader=_StubLoader())
    assert redactor.has_model_detector is False
    with pytest.raises(GateBlockedError, match="model_missing"):
        RedactionGate(redactor).prepare("Ellis Harbour, engineer", Identity())


def test_no_detector_when_only_the_tokenizer_is_missing(settings: Settings) -> None:
    """The detector needs both models; one alone is not enough and nothing is loaded."""
    _install(settings, NAME_MODEL_ID)
    loader = _StubLoader()
    assert build_name_detector(settings, loader=loader) is None
    assert loader.calls == []


def test_detector_loads_from_the_installed_directories_only(settings: Settings) -> None:
    """The loader gets the verified model directory, local files only, and a local cache that
    holds the tokenizer under the layout the library looks up, so no network is needed."""
    model_dir = _install(settings, NAME_MODEL_ID)
    _install(settings, TOKENIZER_MODEL_ID, revision="tokrev")
    loader = _StubLoader()

    detector = build_name_detector(settings, loader=loader)

    assert detector is not None
    path, kwargs = loader.calls[0]
    assert Path(path) == model_dir
    assert kwargs["local_files_only"] is True
    snapshot = (
        Path(kwargs["cache_dir"]) / "models--microsoft--mdeberta-v3-base" / "snapshots" / "tokrev"
    )
    assert (snapshot / "spm.model").read_bytes() == b"synthetic vocabulary"
    assert not (snapshot / INSTALLED_MANIFEST).exists()
    assert (snapshot.parent.parent / "refs" / "main").read_text(encoding="utf-8") == "tokrev"


def test_a_tampered_model_is_not_used(settings: Settings) -> None:
    """A model whose weights no longer match the manifest is treated as not installed."""
    model_dir = _install(settings, NAME_MODEL_ID)
    _install(settings, TOKENIZER_MODEL_ID)
    (model_dir / "model.safetensors").write_bytes(b"changed")
    loader = _StubLoader()
    assert build_name_detector(settings, loader=loader) is None
    assert loader.calls == []


def test_gate_releases_redacted_text_once_the_model_is_installed(settings: Settings) -> None:
    """With the detector the gate no longer blocks, and the name is gone from what it releases."""
    _install(settings, NAME_MODEL_ID)
    _install(settings, TOKENIZER_MODEL_ID)
    redactor = installed_redactor(settings, loader=_StubLoader())
    assert redactor.has_model_detector is True

    text = "Profile\nWorked with Ellis Harbour on the data platform."
    released = RedactionGate(redactor).prepare(text, Identity())

    assert "Ellis Harbour" not in released.text


def test_missing_package_leaves_the_gate_closed(settings: Settings) -> None:
    """If the optional package cannot be imported the redactor has no detector (fail closed)."""
    _install(settings, NAME_MODEL_ID)
    _install(settings, TOKENIZER_MODEL_ID)

    def broken(path: str, **kwargs: Any) -> Any:
        raise ImportError("gliner is not installed")

    assert installed_redactor(settings, loader=broken).has_model_detector is False


def test_default_loader_builds_the_detector_once_per_process(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model load takes tens of seconds, so repeated gate builds in one run share one load."""
    from odyssean.privacy import name_model

    _install(settings, NAME_MODEL_ID)
    _install(settings, TOKENIZER_MODEL_ID)
    loader = _StubLoader()
    monkeypatch.setattr(name_model, "_default_loader", loader)
    monkeypatch.setattr(name_model, "_DETECTORS", {})

    first = installed_redactor(settings)
    second = installed_redactor(settings)

    assert first.has_model_detector
    assert second.has_model_detector
    assert len(loader.calls) == 1
