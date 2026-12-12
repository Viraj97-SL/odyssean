"""Curated AI/ML skill lexicon (FR-26), a versioned data file next to the ESCO extract.

`skill_lexicon.json` holds canonical skills (with an optional link to the bundled ESCO
extract) and the aliases that map to them. `aliases` match case-insensitively on whole words;
`cased_aliases` only with their exact capitalisation, for ambiguous words such as "RAG". The
loader checks the file on every load: unknown skill ids, unknown ESCO URIs and two aliases
that normalise to the same words are errors, so a typo cannot silently drop a skill.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, ValidationError

from odyssean.reference.loader import DATA_DIR, ReferenceDataError, esco_skills

LEXICON_NAME: Final = "skill_lexicon.json"
_TOKEN: Final = re.compile(r"[A-Za-z0-9]+(?:\+\+|#)?")
_DOT_NET: Final = re.compile(r"(?<!\w)\.net\b", re.IGNORECASE)


class LexiconSkill(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str
    esco_uri: str | None = None


class SkillLexicon(BaseModel):
    """The validated lexicon file."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str
    description: str
    skills: dict[str, LexiconSkill]
    aliases: dict[str, str]
    cased_aliases: dict[str, str]
    esco_exclude: list[str]


def words(text: str) -> list[str]:
    """Split text into matchable words, keeping case. "C++", "C#" and ".NET" stay one word."""
    prepared = _DOT_NET.sub(" dotnet ", text).replace("&", " and ")
    return _TOKEN.findall(prepared)


def alias_tokens(alias: str) -> tuple[str, ...]:
    """Case-folded words of an alias, the key used for matching."""
    return tuple(word.casefold() for word in words(alias))


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _check(lexicon: SkillLexicon, data_dir: Path) -> None:
    esco_uris = {skill.uri for skill in esco_skills(data_dir)}
    for skill_id, skill in lexicon.skills.items():
        if skill.esco_uri is not None and skill.esco_uri not in esco_uris:
            raise ReferenceDataError(
                f"{LEXICON_NAME}: {skill_id}: esco_uri not in the ESCO extract"
            )
    seen: dict[tuple[str, ...], str] = {}
    for table in (lexicon.aliases, lexicon.cased_aliases):
        for alias, skill_id in table.items():
            if skill_id not in lexicon.skills:
                raise ReferenceDataError(
                    f"{LEXICON_NAME}: alias {alias!r} -> unknown id {skill_id}"
                )
            key = alias_tokens(alias)
            if (
                not key
                or (key in seen and seen[key] != skill_id)
                or (table is lexicon.cased_aliases and key in seen)
            ):
                raise ReferenceDataError(f"{LEXICON_NAME}: alias {alias!r} is empty or ambiguous")
            seen[key] = skill_id


def load_skill_lexicon(data_dir: Path = DATA_DIR) -> SkillLexicon:
    """Read and validate the lexicon; raises ReferenceDataError if it is damaged."""
    try:
        raw = (data_dir / LEXICON_NAME).read_text(encoding="utf-8")
        lexicon = SkillLexicon.model_validate(json.loads(raw, object_pairs_hook=_no_duplicate_keys))
    except (OSError, ValueError, ValidationError) as exc:
        raise ReferenceDataError(f"cannot read {LEXICON_NAME}: {exc}") from exc
    _check(lexicon, data_dir)
    return lexicon
