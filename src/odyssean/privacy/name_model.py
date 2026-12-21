"""The installed name-detection model, built into the redactor the gate needs (C32, T-39).

The redaction gate refuses to release CV text to a cloud model unless a name detector is
configured. This module builds that detector from two models installed with
`odyssean privacy models fetch`: the GLiNER detector and the tokenizer of its backbone. Both are
verified against their pinned manifests before anything is loaded.

The GLiNER library looks its backbone up by repository name, which would mean a network call.
To keep loading local, the verified tokenizer files are copied into a cache directory under the
models folder, laid out the way the library expects, and the loader is pointed at it. If either
model is missing, damaged or the optional package is absent, no detector is returned and the
gate keeps failing closed.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any, Final

from pydantic import ValidationError

from odyssean.config.settings import Settings
from odyssean.privacy.gliner_detector import (
    GlinerDetector,
    Loader,
    PickledWeightsRefusedError,
    _default_loader,
)
from odyssean.privacy.model_fetch import (
    INSTALLED_MANIFEST,
    InstalledModel,
    installed_models,
    models_root,
)
from odyssean.privacy.model_manifest import ModelIntegrityError, ModelManifest
from odyssean.privacy.redaction import Redactor

NAME_MODEL_ID: Final = "urchade/gliner_multi-v2.1"  # Apache-2.0
TOKENIZER_MODEL_ID: Final = "microsoft/mdeberta-v3-base"  # MIT; config and tokenizer files only
_CACHE_DIRNAME: Final = ".hf-cache"  # dot-prefixed: never listed as an installed model

_log = logging.getLogger(__name__)


def _find(settings: Settings, model_id: str) -> InstalledModel | None:
    return next((m for m in installed_models(settings) if m.model_id == model_id), None)


def _backbone_cache(settings: Settings, tokenizer: InstalledModel) -> Path:
    """Rebuild the local cache entry for the tokenizer from its verified files; return the cache."""
    cache = models_root(settings) / _CACHE_DIRNAME
    repo = cache / ("models--" + tokenizer.model_id.replace("/", "--"))
    if repo.exists():
        shutil.rmtree(repo)
    shutil.copytree(
        tokenizer.path,
        repo / "snapshots" / tokenizer.revision,
        ignore=shutil.ignore_patterns(INSTALLED_MANIFEST),
    )
    (repo / "refs").mkdir()
    (repo / "refs" / "main").write_text(tokenizer.revision, encoding="utf-8")
    return cache


def build_name_detector(
    settings: Settings, *, loader: Loader | None = None
) -> GlinerDetector | None:
    """The detector from the installed models, or None when either one is not installed."""
    model = _find(settings, NAME_MODEL_ID)
    tokenizer = _find(settings, TOKENIZER_MODEL_ID)
    if model is None or tokenizer is None:
        return None
    manifest = ModelManifest.model_validate_json(
        (model.path / INSTALLED_MANIFEST).read_text(encoding="utf-8")
    )
    cache = _backbone_cache(settings, tokenizer)
    base = loader or _default_loader

    def load(path: str, **kwargs: Any) -> Any:
        return base(path, cache_dir=str(cache), **kwargs)

    return GlinerDetector(model.path, manifest, loader=load)


_DETECTORS: dict[tuple[str, str, str], GlinerDetector] = {}  # one load per process


def _cached_detector(settings: Settings) -> GlinerDetector | None:
    """The detector for the installed models, loaded once: a load takes tens of seconds."""
    model = _find(settings, NAME_MODEL_ID)
    tokenizer = _find(settings, TOKENIZER_MODEL_ID)
    if model is None or tokenizer is None:
        return None
    key = (str(model.path), model.revision, tokenizer.revision)
    if key not in _DETECTORS:
        detector = build_name_detector(settings)
        if detector is None:
            return None
        _DETECTORS[key] = detector
    return _DETECTORS[key]


def installed_redactor(settings: Settings, *, loader: Loader | None = None) -> Redactor:
    """A redactor with the name detector when it can be built; the pattern pass alone otherwise.

    With the default loader the detector is kept for the life of the process; a `loader` (tests)
    always builds a fresh one.
    """
    try:
        if loader is None:
            detector = _cached_detector(settings)
        else:
            detector = build_name_detector(settings, loader=loader)
    except (
        ImportError,
        OSError,
        ValidationError,
        ModelIntegrityError,
        PickledWeightsRefusedError,
    ) as exc:
        _log.warning("name model could not be loaded", extra={"error": type(exc).__name__})
        return Redactor()
    return Redactor([detector] if detector is not None else [])
