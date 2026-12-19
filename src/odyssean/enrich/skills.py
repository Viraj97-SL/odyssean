"""Skill extraction (FR-26): curated AI/ML aliases plus ESCO knowledge skills.

Text is split into words and matched against alias word sequences, longest first and without
overlap, so work is linear in the text and bounded by `MAX_SCAN_CHARS`. Each hit gives the
canonical label, the alias that matched, and the ESCO URI when the skill has one.

ESCO preferred labels of type "knowledge" (at most three words, no brackets, not on the
lexicon's exclusion list) also match, with the label itself as the alias; ESCO's own alternative
labels are not used because the extract's are too generic ("algorithm", "formulae").
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache, cached_property
from typing import Final

from odyssean.domain.job import Skill
from odyssean.reference.loader import esco_skills
from odyssean.reference.skills import SkillLexicon, alias_tokens, load_skill_lexicon, words

MAX_SCAN_CHARS: Final = 30_000
MAX_ESCO_WORDS: Final = 3
MIN_ESCO_CHARS: Final = 4

_Key = tuple[str, ...]


@dataclass(frozen=True)
class _Entry:
    skill_id: str
    alias: str


@dataclass(frozen=True)
class SkillMatcher:
    """Alias tables built once from the lexicon and the ESCO extract."""

    insensitive: dict[_Key, _Entry]
    sensitive: dict[_Key, _Entry]
    skills: dict[str, Skill]
    longest: int

    @cached_property
    def _first_sensitive(self) -> frozenset[str]:
        return frozenset(key[0] for key in self.sensitive if key)

    @cached_property
    def _first_insensitive(self) -> frozenset[str]:
        return frozenset(key[0] for key in self.insensitive if key)

    def extract(self, text: str) -> list[Skill]:
        found: dict[str, Skill] = {}
        tokens = words(text[:MAX_SCAN_CHARS])
        folded = [token.casefold() for token in tokens]
        index = 0
        while index < len(tokens):
            span = self._match_at(tokens, folded, index)
            if span is None:
                index += 1
                continue
            entry, length = span
            if entry.skill_id not in found:
                base = self.skills[entry.skill_id]
                found[entry.skill_id] = Skill(
                    label=base.label, alias=entry.alias, esco_uri=base.esco_uri
                )
            index += length
        return list(found.values())

    def _match_at(
        self, tokens: list[str], folded: list[str], index: int
    ) -> tuple[_Entry, int] | None:
        # A match starts with one of the alias first words; most text positions start none.
        if (
            tokens[index] not in self._first_sensitive
            and folded[index] not in self._first_insensitive
        ):
            return None
        for length in range(min(self.longest, len(tokens) - index), 0, -1):
            entry = self.sensitive.get(tuple(tokens[index : index + length]))
            entry = entry or self.insensitive.get(tuple(folded[index : index + length]))
            if entry is not None:
                return entry, length
        return None


def _esco_only(lexicon: SkillLexicon) -> list[tuple[str, str, str]]:
    linked = {s.esco_uri for s in lexicon.skills.values() if s.esco_uri}
    excluded = {label.casefold() for label in lexicon.esco_exclude}
    chosen = []
    for skill in esco_skills():
        label = skill.preferred_label
        if (
            skill.skill_type == "knowledge"
            and skill.uri not in linked
            and label.casefold() not in excluded
            and "(" not in label
            and len(label) >= MIN_ESCO_CHARS
            and len(label.split()) <= MAX_ESCO_WORDS
        ):
            chosen.append((f"esco:{skill.uri}", label, skill.uri))
    return chosen


def build_matcher(lexicon: SkillLexicon) -> SkillMatcher:
    """Build the lookup tables; curated aliases win over ESCO labels on a clash."""
    skills = {sid: Skill(label=s.label, esco_uri=s.esco_uri) for sid, s in lexicon.skills.items()}
    insensitive = {alias_tokens(a): _Entry(sid, a) for a, sid in lexicon.aliases.items()}
    sensitive = {tuple(words(a)): _Entry(sid, a) for a, sid in lexicon.cased_aliases.items()}
    for skill_id, label, uri in _esco_only(lexicon):
        skills[skill_id] = Skill(label=label, esco_uri=uri)
        insensitive.setdefault(alias_tokens(label), _Entry(skill_id, label))
    longest = max(len(key) for key in (*insensitive, *sensitive))
    return SkillMatcher(insensitive, sensitive, skills, longest)


@cache
def default_matcher() -> SkillMatcher:
    return build_matcher(load_skill_lexicon())


def extract_skills(text: str) -> list[Skill]:
    """Skills mentioned in `text`, in order of first mention, one entry per skill (FR-26)."""
    return default_matcher().extract(text)
