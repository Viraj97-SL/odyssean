"""spaCy `en_core_web_sm` PERSON detection (EXP-018 arm A3). Local, no network, never downloads.

The model is installed explicitly as a pinned wheel (`scripts/cvml/install_spacy_model.py` checks
the wheel's SHA-256 against `spacy_model_manifest.json` before `uv pip install`); this module only
loads what is installed, and refuses a version other than the pinned one. `SpacyPersonDetector` is
an `EntityDetector`, so it plugs into `privacy.redaction.Redactor` unchanged.
"""

from __future__ import annotations

import importlib.metadata
import json
import re
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from odyssean.privacy.spans import PiiSpan

MANIFEST_PATH: Final = Path(__file__).with_name("spacy_model_manifest.json")
_KEPT_PIPES: Final = ("tok2vec", "ner")
_PRONOUNS: Final = re.compile(r"\s*[(\[](?:she|he|they|it|ze|xe)\b[^)\]]*[)\]]\s*$", re.IGNORECASE)
_HEADER_LINES: Final = 8
_MIN_NAME_TOKENS: Final = 2


class ModelNotInstalledError(RuntimeError):
    """The pinned spaCy model is missing or a different version; nothing is downloaded."""


def pinned_manifest() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return data


@lru_cache(maxsize=1)
def load_pipeline() -> Any:
    """The installed `en_core_web_sm`, with only the tokeniser, tok2vec and NER switched on."""
    import spacy

    manifest = pinned_manifest()
    try:
        installed = importlib.metadata.version(manifest["package"])
    except importlib.metadata.PackageNotFoundError as exc:
        raise ModelNotInstalledError(
            "en_core_web_sm is not installed; run scripts/cvml/install_spacy_model.py"
        ) from exc
    if installed != manifest["version"]:
        raise ModelNotInstalledError(
            f"en_core_web_sm {installed} is installed, {manifest['version']} is pinned"
        )
    disabled = [p for p in spacy.load(manifest["model_id"]).pipe_names if p not in _KEPT_PIPES]
    return spacy.load(manifest["model_id"], exclude=disabled)


class SpacyPersonDetector:
    """PERSON entities of `en_core_web_sm` as `person_name` spans."""

    name = "spacy-en_core_web_sm"

    def detect(self, text: str) -> list[PiiSpan]:
        doc = load_pipeline()(text)
        return [
            PiiSpan(start=e.start_char, end=e.end_char, label="person_name")
            for e in doc.ents
            if e.label_ == "PERSON" and e.end_char > e.start_char
        ]


def header_person(lines: Sequence[str], pipeline: Any | None = None) -> str | None:
    """The first PERSON entity of two or more words in the header lines, or None.

    The lines are set one per line so the entity cannot run across a line break."""
    nlp = pipeline or load_pipeline()
    block = "\n".join(_PRONOUNS.sub("", line) for line in lines[:_HEADER_LINES])
    for entity in nlp(block).ents:
        name = " ".join(entity.text.split())
        if entity.label_ == "PERSON" and len(name.split()) >= _MIN_NAME_TOKENS:
            return name
    return None


class NameHooks:
    """A `CvHooks` that only has an opinion about the header name.

    `mode` is `ner` (the model's answer replaces the rule's, None when it finds no one) or
    `union` (the rule's answer is kept; the model fills in only when the rule found none)."""

    def __init__(self, mode: str = "union") -> None:
        if mode not in {"ner", "union"}:
            raise ValueError("mode must be 'ner' or 'union'")
        self._mode = mode

    def heading(self, line_start: int, line: str) -> str:
        return "abstain"

    def vetoes_anchor(self, line_start: int, line: str) -> bool:
        return False

    def title_first(self, header: str, first: str, second: str) -> bool | None:
        return None

    def header_name(self, lines: Sequence[str], rule_name: str | None) -> str | None:
        found = header_person(lines)
        if self._mode == "ner":
            return found
        return rule_name or found
