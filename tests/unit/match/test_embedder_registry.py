"""FR-17 (AC-17), C48: embedder protocol, registry, pinned-model loading and the embedding cache."""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from fake_embedder import FakeEmbedder, make_job

from odyssean.config.settings import Settings
from odyssean.match.embedder_adapters import EmbedderIdentity, SbertEmbedder, default_loader
from odyssean.match.embedder_registry import build_embedder, embedder_spec, registered_embedders
from odyssean.match.embedders import QUERY_TITLE_CHARS, EmbeddingCache
from odyssean.match.stages import StageUnavailableError
from odyssean.privacy.model_fetch import FetchEntry, FetchFile, fetch_model, installed_models

WEIGHTS = b"synthetic weights"
SBERT_ID = "sentence-transformers/all-MiniLM-L6-v2"


class _Transport:
    def download(self, url: str, destination: Path) -> None:
        destination.write_bytes(WEIGHTS)


class _FakeModel:
    """Stands in for a loaded SentenceTransformer."""

    def __init__(self, dimension: int) -> None:
        self._dimension = dimension

    def get_sentence_embedding_dimension(self) -> int:
        return self._dimension

    def encode(self, texts: Sequence[str], **_: Any) -> list[list[float]]:
        return [[float(len(t))] * self._dimension for t in texts]


def _settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, data_dir=tmp_path / "data")


def _install(settings: Settings, model_id: str, weights_format: str = "safetensors") -> None:
    entry = FetchEntry(
        model_id=model_id,
        revision="rev-pinned",
        licence="Apache-2.0",
        weights_format=weights_format,
        base_url="https://example.org/models",
        files=[FetchFile(name="model.safetensors", sha256=hashlib.sha256(WEIGHTS).hexdigest())],
    )
    fetch_model(settings, entry, transport=_Transport())


def test_cache_recomputes_on_hash_change() -> None:
    """AC-17: an unchanged text is served from the cache; changed text is embedded again."""
    embedder, cache = FakeEmbedder(), EmbeddingCache()
    first = cache.embed(embedder, ["ml engineer", "data analyst"])
    again = cache.embed(embedder, ["ml engineer", "data analyst"])
    assert again == first
    assert len(embedder.calls) == 1
    changed = cache.embed(embedder, ["ml engineer", "data scientist"])
    assert embedder.calls[-1] == ["data scientist"]
    assert changed[0] == first[0]
    assert changed[1] != first[1]


def test_cache_is_keyed_by_model_id_and_dedupes_misses() -> None:
    cache, one, other = EmbeddingCache(), FakeEmbedder(), FakeEmbedder()
    other.model_id = "fake/other"
    cache.embed(one, ["a", "a", "b"])
    assert one.calls == [["a", "b"]]
    cache.embed(other, ["a"])
    assert other.calls == [["a"]]


def test_sbert_is_registered_with_its_identity() -> None:
    spec = embedder_spec("sbert")
    assert (spec.model_id, spec.dimension, spec.licence) == (SBERT_ID, 384, "Apache-2.0")
    assert "sbert" in registered_embedders()


def test_unknown_embedder_name_is_refused() -> None:
    with pytest.raises(KeyError):
        embedder_spec("nope")


def test_not_installed_model_is_a_missing_stage(tmp_path: Path) -> None:
    """FR-22: no pinned model on disk means unavailable, never a download."""
    with pytest.raises(StageUnavailableError, match="not installed"):
        build_embedder("sbert", _settings(tmp_path), loader=lambda path: _FakeModel(384))


def test_missing_package_is_a_missing_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    _install(settings, SBERT_ID)
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(StageUnavailableError, match="sentence-transformers"):
        build_embedder("sbert", settings)


def test_installed_model_builds_an_embedder_with_pinned_identity(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _install(settings, SBERT_ID)
    embedder = build_embedder("sbert", settings, loader=lambda path: _FakeModel(384))
    assert (embedder.model_id, embedder.revision, embedder.dimension) == (
        SBERT_ID,
        "rev-pinned",
        384,
    )
    assert embedder.licence == "Apache-2.0"
    vectors = embedder.embed(["ab", "abc"])
    assert [len(v) for v in vectors] == [384, 384]


def test_dimension_mismatch_is_refused(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _install(settings, SBERT_ID)
    with pytest.raises(StageUnavailableError, match="dimension"):
        build_embedder("sbert", settings, loader=lambda path: _FakeModel(10))


def test_pickled_weights_are_refused(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    _install(settings, SBERT_ID, weights_format="pickle")
    with pytest.raises(StageUnavailableError, match="pickle"):
        build_embedder("sbert", settings, loader=lambda path: _FakeModel(384))


@pytest.mark.slow
def test_real_sbert_model_embeds(tmp_path: Path) -> None:
    """Needs the `ml` extra and an installed, pinned model; skipped otherwise."""
    pytest.importorskip("sentence_transformers")
    from odyssean.config.settings import Settings as RealSettings

    settings = RealSettings(_env_file=None)
    try:
        embedder = build_embedder("sbert", settings)
    except StageUnavailableError as exc:
        pytest.skip(str(exc))
    vector = embedder.embed(["machine learning engineer"])[0]
    assert len(vector) == embedder.dimension


JOBBERT_ID = "TechWolf/JobBERT-v2"


def test_both_registered_and_manifest_records_model_id(tmp_path: Path) -> None:
    """AC-17: sbert and jobbert are registered; the pinned manifest records each model id."""
    assert registered_embedders() == ("jobbert", "sbert")
    settings = _settings(tmp_path)
    _install(settings, SBERT_ID)
    _install(settings, JOBBERT_ID)
    assert {m.model_id for m in installed_models(settings)} == {SBERT_ID, JOBBERT_ID}
    sbert = build_embedder("sbert", settings, loader=lambda path: _FakeModel(384))
    jobbert = build_embedder("jobbert", settings, loader=lambda path: _FakeModel(1024))
    assert (sbert.model_id, jobbert.model_id) == (SBERT_ID, JOBBERT_ID)
    assert (jobbert.dimension, jobbert.licence) == (1024, "Apache-2.0")  # licence from manifest


def test_jobbert_embeds_the_title_only_and_loads_no_remote_code(tmp_path: Path) -> None:
    """The title-oriented recipe: the posting is its title; the CV side is a capped opening."""
    settings = _settings(tmp_path)
    _install(settings, JOBBERT_ID)
    seen: dict[str, Any] = {}

    def loader(path: str) -> _FakeModel:
        seen["path"] = path
        return _FakeModel(1024)

    jobbert = build_embedder("jobbert", settings, loader=loader)
    posting = make_job("j1", "Senior ML Engineer", "A long description about pytorch " * 50)
    assert jobbert.document_text(posting) == "Senior ML Engineer"
    assert len(jobbert.query_text("word " * 500)) <= QUERY_TITLE_CHARS
    sbert_text = SbertEmbedder(
        EmbedderIdentity(SBERT_ID, "r", 384, "Apache-2.0"), "p", lambda p: _FakeModel(384)
    ).document_text(posting)
    assert "pytorch" in sbert_text


def test_default_loader_never_asks_for_remote_code(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class _Module:
        @staticmethod
        def SentenceTransformer(path: str, **kwargs: Any) -> str:  # noqa: N802
            captured.update(kwargs)
            return "model"

    monkeypatch.setitem(sys.modules, "sentence_transformers", _Module)
    assert default_loader("somewhere") == "model"
    assert captured["trust_remote_code"] is False
    assert captured["local_files_only"] is True


@pytest.mark.slow
def test_real_jobbert_model_embeds() -> None:
    """Needs the `ml` extra and an installed, pinned model; skipped otherwise."""
    pytest.importorskip("sentence_transformers")
    try:
        embedder = build_embedder("jobbert", Settings(_env_file=None))
    except StageUnavailableError as exc:
        pytest.skip(str(exc))
    assert len(embedder.embed(["machine learning engineer"])[0]) == embedder.dimension
