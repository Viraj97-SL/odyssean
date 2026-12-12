"""FR-8, T-39, C32: the EntityDetector protocol and the GLiNER adapter (fake model, no extra)."""

import hashlib
import os
from pathlib import Path
from typing import Any, Literal

import pytest

from odyssean.privacy.detectors import EntityDetector
from odyssean.privacy.gliner_detector import GlinerDetector, PickledWeightsRefusedError
from odyssean.privacy.model_manifest import ModelFile, ModelManifest
from odyssean.privacy.spans import PiiSpan


class StubDetector:
    """Any object with `name` and `detect` is a detector."""

    name = "stub"

    def detect(self, text: str) -> list[PiiSpan]:
        start = text.find("Ada")
        return [PiiSpan(start=start, end=start + 3, label="person_name")] if start >= 0 else []


class FakeGliner:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def predict_entities(
        self, text: str, labels: list[str], threshold: float
    ) -> list[dict[str, Any]]:
        self.calls.append(text)
        out = []
        for word, label in (("Ada Placeholder", "person"), ("Northwind", "organization")):
            at = text.find(word)
            if at >= 0 and label in labels:
                out.append({"start": at, "end": at + len(word), "label": label, "score": 0.9})
        return out


def _model_dir(
    tmp_path: Path, weights_format: Literal["safetensors", "pickle"] = "safetensors"
) -> tuple[Path, ModelManifest]:
    (tmp_path / "config.json").write_bytes(b"{}")
    manifest = ModelManifest(
        model_id="synthetic/gliner",
        revision="r1",
        licence="Apache-2.0",
        weights_format=weights_format,
        files=[ModelFile(name="config.json", sha256=hashlib.sha256(b"{}").hexdigest())],
    )
    return tmp_path, manifest


def test_stub_detector_contract() -> None:
    detector: EntityDetector = StubDetector()
    assert isinstance(detector, EntityDetector)
    assert detector.detect("Hi Ada") == [PiiSpan(start=3, end=6, label="person_name")]


def test_adapter_maps_labels_and_never_passes_trust_remote_code(tmp_path: Path) -> None:
    directory, manifest = _model_dir(tmp_path)
    seen: dict[str, Any] = {}

    def loader(path: str, **kwargs: Any) -> FakeGliner:
        seen.update(path=path, **kwargs)
        return FakeGliner()

    detector = GlinerDetector(directory, manifest, loader=loader)
    spans = detector.detect("Ada Placeholder worked at Northwind.")
    assert {(s.label, s.start) for s in spans} == {("person_name", 0), ("organisation", 26)}
    assert seen["local_files_only"] is True
    assert "trust_remote_code" not in seen
    assert isinstance(detector, EntityDetector)


def test_long_text_is_chunked_with_offsets_shifted(tmp_path: Path) -> None:
    directory, manifest = _model_dir(tmp_path)
    model = FakeGliner()
    detector = GlinerDetector(directory, manifest, loader=lambda _p, **_k: model, chunk_chars=100)
    text = ("filler line of text\n" * 20) + "Ada Placeholder\n" + ("more filler text\n" * 10)
    spans = detector.detect(text)
    assert len(model.calls) > 1
    (name,) = [s for s in spans if s.label == "person_name"]
    assert text[name.start : name.end] == "Ada Placeholder"


def test_pickled_weights_refused_unless_accepted(tmp_path: Path) -> None:
    directory, manifest = _model_dir(tmp_path, weights_format="pickle")
    with pytest.raises(PickledWeightsRefusedError):
        GlinerDetector(directory, manifest, loader=lambda _p, **_k: FakeGliner())
    GlinerDetector(
        directory, manifest, loader=lambda _p, **_k: FakeGliner(), accept_pickled_weights=True
    )


def test_tampered_model_refuses_to_load(tmp_path: Path) -> None:
    directory, manifest = _model_dir(tmp_path)
    (directory / "config.json").write_bytes(b"{ }")
    from odyssean.privacy.model_manifest import ModelIntegrityError

    with pytest.raises(ModelIntegrityError):
        GlinerDetector(directory, manifest, loader=lambda _p, **_k: FakeGliner())


@pytest.mark.slow
def test_real_gliner_model_detects_a_synthetic_name() -> None:
    pytest.importorskip("gliner")
    model_dir = os.environ.get("ODYSSEAN_TEST_GLINER_DIR")
    manifest_file = os.environ.get("ODYSSEAN_TEST_GLINER_MANIFEST")
    if not model_dir or not manifest_file:
        pytest.skip("set ODYSSEAN_TEST_GLINER_DIR and ODYSSEAN_TEST_GLINER_MANIFEST")
    manifest = ModelManifest.model_validate_json(Path(manifest_file).read_text(encoding="utf-8"))
    detector = GlinerDetector(Path(model_dir), manifest, accept_pickled_weights=True)
    spans = detector.detect("Ada Placeholder is a machine learning engineer in Manchester.")
    assert any(s.label == "person_name" for s in spans)
