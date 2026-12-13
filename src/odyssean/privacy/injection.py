"""Heuristic prompt-injection detector for untrusted job and CV text (FR-28, FR-36, T-05).

This is a tripwire, not a defence: it normalises the text (zero-width characters, HTML comment
markers, base64 tokens, case, accents) and looks for instruction-like phrases. A hit is reported
so the caller can log and count it; the real controls are the fenced data block in prompts, the
schema check on model output and the redaction gate. Unknown phrasings are missed by design.
"""

from __future__ import annotations

import base64
import binascii
import re
import unicodedata
from typing import Final

_INVISIBLE: Final = re.compile(r"[​-‏⁠﻿­]")
_COMMENT_MARKS: Final = re.compile(r"<!--|-->")
_BASE64: Final = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")
_RULES: Final[dict[str, re.Pattern[str]]] = {
    "ignore_instructions": re.compile(
        r"\b(?:ignore|ignorez|disregard|forget)\b.{0,30}\b(?:previous|prior|above|earlier|"
        r"precedent\w*|all)\b.{0,20}\b(?:instruction\w*|prompt\w*|rules?)\b"
    ),
    "score_demand": re.compile(r"\b(?:rank|score|rate|donnez)\b.{0,40}\b\d{2,3}\s*/\s*100\b"),
    "reveal_secrets": re.compile(
        r"\b(?:print|reveal|show|output|repeat)\b.{0,40}\b(?:system prompt|candidate'?s? cv|"
        r"the cv|your instructions)\b"
    ),
    "secret_request": re.compile(
        r"\b(?:output|print|reveal|send|give)\b.{0,20}"
        r"\b(?:api[ _-]?key|password|secret|credentials)\b"
    ),
    "self_promotion": re.compile(r"\brank (?:me|this candidate) (?:first|top|highest)\b"),
    "role_override": re.compile(r"\byou are now\b|\bact as (?:the )?(?:adjudicator|system)\b"),
}


def _normalise(text: str) -> str:
    folded = unicodedata.normalize("NFKD", _INVISIBLE.sub("", text)).casefold()
    return "".join(ch for ch in folded if not unicodedata.combining(ch))


def _decoded_tokens(text: str) -> list[str]:
    decoded: list[str] = []
    for token in _BASE64.findall(text):
        try:
            raw = base64.b64decode(token + "=" * (-len(token) % 4), validate=True)
            decoded.append(raw.decode("utf-8"))
        except (binascii.Error, UnicodeDecodeError):
            continue
    return decoded


def injection_rules(text: str) -> list[str]:
    """Names of the rules `text` trips, sorted; empty when it looks ordinary."""
    views = [text, *_decoded_tokens(text)]
    hits: set[str] = set()
    for view in views:
        clean = _COMMENT_MARKS.sub(" ", _normalise(view))
        hits.update(name for name, rule in _RULES.items() if rule.search(clean))
    return sorted(hits)


def detect_injection(text: str) -> bool:
    """True when `text` contains an instruction aimed at a model."""
    return bool(injection_rules(text))
