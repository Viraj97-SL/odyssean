"""Registry of the known embedders and the pinned-model loader (FR-17, C48, C49).

`MatchingSettings.embedder` names an entry. `build_embedder` resolves it to a model directory
that `privacy.model_fetch` installed and verified against the checksum-pinned manifest
(`models_manifest.json`); nothing is downloaded here. A model that is not installed, is pickled,
or whose package is missing raises `StageUnavailableError`, which the orchestrator records as
"embedder unavailable" (FR-22).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from odyssean.config.settings import Settings
from odyssean.match.embedder_adapters import (
    EmbedderIdentity,
    JobBertEmbedder,
    Loader,
    SbertEmbedder,
    SentenceTransformerEmbedder,
)
from odyssean.match.embedders import Embedder
from odyssean.match.stages import StageUnavailableError
from odyssean.privacy.model_fetch import InstalledModel, installed_models


@dataclass(frozen=True)
class EmbedderSpec:
    """A registered embedder: the model it needs and the class that wraps it."""

    name: str
    model_id: str
    dimension: int
    licence: str
    adapter: type[SentenceTransformerEmbedder]


_SPECS: Mapping[str, EmbedderSpec] = {
    "sbert": EmbedderSpec(
        "sbert", "sentence-transformers/all-MiniLM-L6-v2", 384, "Apache-2.0", SbertEmbedder
    ),
    # 1024, not BERT's 768: JobBERT-v2 ends in an Asym Dense layer (768 to 1024).
    "jobbert": EmbedderSpec("jobbert", "TechWolf/JobBERT-v2", 1024, "MIT", JobBertEmbedder),
}


def registered_embedders() -> tuple[str, ...]:
    return tuple(sorted(_SPECS))


def embedder_spec(name: str) -> EmbedderSpec:
    try:
        return _SPECS[name]
    except KeyError:
        known = ", ".join(registered_embedders())
        raise KeyError(f"unknown embedder {name!r}; known: {known}") from None


def find_installed_model(settings: Settings, model_id: str) -> InstalledModel:
    for model in installed_models(settings):
        if model.model_id == model_id:
            return model
    raise StageUnavailableError(
        f"{model_id} is not installed (run `odyssean privacy models fetch {model_id}`)"
    )


def build_embedder(name: str, settings: Settings, *, loader: Loader | None = None) -> Embedder:
    """The embedder `name`, loaded from its verified local directory."""
    spec = embedder_spec(name)
    model = find_installed_model(settings, spec.model_id)
    if model.weights_format == "pickle":
        raise StageUnavailableError(f"{spec.model_id}: pickled weights are refused")
    identity = EmbedderIdentity(spec.model_id, model.revision, spec.dimension, model.licence)
    return spec.adapter(identity, str(model.path), loader)
