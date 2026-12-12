"""GLiNER adapter behind `EntityDetector` (C32, FR-8, T-39).

The model comes from a pinned local directory, verified against its manifest before loading;
`local_files_only=True` and no `trust_remote_code`, so nothing is fetched or executed from a
remote repository. Pickled weights can execute code on load, so a manifest with
`weights_format="pickle"` is refused unless the caller passes `accept_pickled_weights=True`
(explicit, never defaulted). The `gliner` import is lazy: the base install and the default
tests never need it.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from odyssean.privacy.model_manifest import ModelManifest, verify_model_dir
from odyssean.privacy.spans import EntityLabel, PiiSpan

DEFAULT_THRESHOLD: Final = 0.5
DEFAULT_CHUNK_CHARS: Final = 1200
_LABELS: Final[dict[str, EntityLabel]] = {
    "person": "person_name",
    "organization": "organisation",
    "address": "address",
    "date of birth": "date_of_birth",
}

Loader = Callable[..., Any]


class PickledWeightsRefusedError(Exception):
    """The manifest says the weights are pickled and the caller did not accept that risk."""


def _default_loader(path: str, **kwargs: Any) -> Any:
    from gliner import GLiNER  # lazy: optional `cv` extra

    return GLiNER.from_pretrained(path, **kwargs)


def _chunks(text: str, size: int) -> list[tuple[int, str]]:
    """Split on line boundaries into pieces of about `size` characters, with their offsets."""
    pieces: list[tuple[int, str]] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            newline = text.rfind("\n", start, end)
            end = newline + 1 if newline > start else end
        pieces.append((start, text[start:end]))
        start = end
    return pieces


class GlinerDetector:
    """Names and organisations (and, if the model offers them, addresses) via a local GLiNER."""

    name = "gliner"

    def __init__(
        self,
        model_dir: Path,
        manifest: ModelManifest,
        *,
        loader: Loader | None = None,
        threshold: float = DEFAULT_THRESHOLD,
        chunk_chars: int = DEFAULT_CHUNK_CHARS,
        accept_pickled_weights: bool = False,
    ) -> None:
        if manifest.weights_format == "pickle" and not accept_pickled_weights:
            raise PickledWeightsRefusedError(
                f"{manifest.model_id} ships pickled weights; convert to safetensors or accept"
            )
        verify_model_dir(model_dir, manifest)
        self._model = (loader or _default_loader)(str(model_dir), local_files_only=True)
        self._threshold = threshold
        self._chunk_chars = chunk_chars

    def detect(self, text: str) -> list[PiiSpan]:
        spans: list[PiiSpan] = []
        for offset, piece in _chunks(text, self._chunk_chars):
            for hit in self._model.predict_entities(piece, list(_LABELS), self._threshold):
                label = _LABELS.get(str(hit["label"]))
                if label is not None and hit["end"] > hit["start"]:
                    spans.append(
                        PiiSpan(start=offset + hit["start"], end=offset + hit["end"], label=label)
                    )
        return spans
