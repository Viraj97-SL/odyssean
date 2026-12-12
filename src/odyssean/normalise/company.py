"""Company-name normalisation (FR-16): a stable key for joining and de-duplicating employers.

Steps: Unicode NFKC, case-fold, "&" to "and", drop parentheticals and punctuation, strip legal
suffixes (Ltd, Limited, PLC, Inc and similar) and a leading "the", then apply the alias table.
The key is never shown to users; `company_name` keeps the name as posted.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

LEGAL_SUFFIXES: Final = frozenset(
    {
        "ltd", "limited", "plc", "llp", "llc", "lp", "inc", "incorporated", "corp",
        "corporation", "co", "company", "gmbh", "ag", "bv", "nv", "sa", "sas", "srl",
        "pty", "pvt",
    }
)  # fmt: skip
# Applied after suffix stripping. Targets must already be normalised (tested).
COMPANY_ALIASES: Final[dict[str, str]] = {
    "facebook": "meta",
    "facebook uk": "meta",
    "meta platforms": "meta",
    "meta platforms ireland": "meta",
    "deep mind": "deepmind",
    "deepmind technologies": "deepmind",
    "google deepmind": "deepmind",
}
_PARENTHETICAL = re.compile(r"\([^)]{0,80}\)")
_DOT_AFTER_LETTER = re.compile(r"(?<=\b\w)\.")
_NON_WORD = re.compile(r"[^\w\s]|_")
_CONNECTORS: Final = frozenset({"and"})
_MAX_NAME_CHARS: Final = 300
_APOSTROPHES: Final = {0x27: None, 0x2019: None}


def _clean(name: str) -> str:
    text = unicodedata.normalize("NFKC", name[:_MAX_NAME_CHARS]).casefold()
    text = text.replace("&", " and ").translate(_APOSTROPHES)
    text = _PARENTHETICAL.sub(" ", text)
    text = _DOT_AFTER_LETTER.sub("", text)
    return " ".join(_NON_WORD.sub(" ", text).split())


def _strip_edges(words: list[str]) -> list[str]:
    """Drop trailing legal suffixes and connectors, and a leading "the", while words remain."""
    changed = True
    while changed and len(words) > 1:
        changed = False
        if words[-1] in LEGAL_SUFFIXES or words[-1] in _CONNECTORS:
            words, changed = words[:-1], True
        elif words[0] == "the":
            words, changed = words[1:], True
    return words


def normalise_company(name: str) -> str:
    """Return the normalised company key; raises ValueError for a blank name."""
    if not name.strip():
        raise ValueError("blank company name")
    cleaned = _clean(name)
    if not cleaned:  # only punctuation or a parenthetical: keep what was posted, folded
        return " ".join(unicodedata.normalize("NFKC", name[:_MAX_NAME_CHARS]).casefold().split())
    key = " ".join(_strip_edges(cleaned.split()))
    return COMPANY_ALIASES.get(key, key)
