"""Does reworded text add a fact that the original wording did not have? (FR-23, C61)

A deliberately conservative, deterministic test. Reworded text is refused when it contains a
number the original lacks, a distinctive word (a capitalised word inside a sentence, a word with
inner capitals, digits or `+#@`) the original lacks, a skill from the lexicon the original does not
mention, wording that reads as an instruction to a model, or, for a gap, wording that says the
user lacks the skill. Plain connecting words are free, so a faithful rewording passes; the cost
is that a rewording using a new proper noun or skill is refused and the structured text is shown.
"""

from __future__ import annotations

import re
from typing import Final

from odyssean.enrich.skills import extract_skills
from odyssean.privacy.injection import detect_injection

_TOKEN: Final = re.compile(r"[\w+#@£.\-/]*\w[\w+#@£.\-/]*")
_EDGE: Final = ".,;:!?()[]\"'"
_SENTENCE_END: Final = (".", "!", "?")
_LACK: Final = re.compile(
    r"\b(?:lack|lacks|lacking|missing|miss|don'?t have|do not have|no experience|without)\b",
    re.IGNORECASE,
)


def _tokens(text: str) -> list[tuple[str, bool]]:
    """Each token stripped of edge punctuation, with whether it starts a sentence."""
    result: list[tuple[str, bool]] = []
    starts = True
    for raw in _TOKEN.findall(text):
        result.append((raw.strip(_EDGE), starts))
        starts = raw.endswith(_SENTENCE_END)
    return [(t, s) for t, s in result if t]


def _distinctive(token: str, *, starts_sentence: bool) -> bool:
    if any(ch.isdigit() or ch in "+#@£" for ch in token):
        return True
    if any(ch.isupper() for ch in token[1:]):
        return True
    return token[0].isupper() and not starts_sentence


def _skill_keys(text: str) -> set[str]:
    return {skill.esco_uri or skill.label.casefold() for skill in extract_skills(text)}


def adds_facts(original: str, reworded: str, *, is_gap: bool = False) -> bool:
    """True when `reworded` says something `original` does not (see the module docstring)."""
    if detect_injection(reworded) or (is_gap and _LACK.search(reworded)):
        return True
    known = {token.casefold() for token, _ in _tokens(original)}
    for token, starts in _tokens(reworded):
        if _distinctive(token, starts_sentence=starts) and token.casefold() not in known:
            return True
    numbers = {t for t, _ in _tokens(reworded) if any(ch.isdigit() for ch in t)}
    if not numbers <= {t for t, _ in _tokens(original) if any(ch.isdigit() for ch in t)}:
        return True
    return not _skill_keys(reworded) <= _skill_keys(original)
