"""Sponsorship (FR-25): the licensed-sponsor register join and the text signals, kept apart.

`match_sponsor` answers "is this employer on the Home Office register?" from the company name
alone: an exact match on the normalised name, else a fuzzy match (rapidfuzz ratio) at or above
`FUZZY_CUTOFF`, with the method and score recorded. An empty register gives `None` (unknown),
never `False`. Fuzzy matching is skipped for very short names, where one edit is a different
company. `text_sponsorship` reads only the posting text ("no visa sponsorship", "British citizens
only") and never looks at the register, so the two can disagree and both are stored.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Final, Literal

from rapidfuzz import fuzz, process
from sqlalchemy import Connection, select

from odyssean.storage.tables import sponsor

FUZZY_CUTOFF: Final = 92.0
MIN_FUZZY_CHARS: Final = 6
MAX_SCAN_CHARS: Final = 20_000
MatchMethod = Literal["exact", "fuzzy", "none", "register_unavailable"]


@dataclass(frozen=True)
class SponsorMatch:
    """`licensed` is None when no register is loaded; `score` is 0-100."""

    licensed: bool | None
    method: MatchMethod
    score: float
    matched_name: str | None = None


@dataclass(frozen=True)
class SponsorIndex:
    """Normalised sponsor names, one entry per organisation however many routes it holds."""

    names: frozenset[str]
    ordered: tuple[str, ...]

    @classmethod
    def from_names(cls, names: Iterable[str]) -> SponsorIndex:
        unique = frozenset(n for n in names if n)
        return cls(unique, tuple(sorted(unique)))

    @property
    def is_empty(self) -> bool:
        return not self.names

    def __len__(self) -> int:
        return len(self.names)


def load_sponsor_index(conn: Connection) -> SponsorIndex:
    """The index over the current `sponsor` table."""
    return SponsorIndex.from_names(
        conn.execute(select(sponsor.c.org_name_norm).distinct()).scalars()
    )


def match_sponsor(company_norm: str, index: SponsorIndex) -> SponsorMatch:
    """Join a normalised company name to the register (FR-25)."""
    if index.is_empty:
        return SponsorMatch(None, "register_unavailable", 0.0)
    if company_norm in index.names:
        return SponsorMatch(True, "exact", 100.0, company_norm)
    if len(company_norm) >= MIN_FUZZY_CHARS:
        best = process.extractOne(
            company_norm, index.ordered, scorer=fuzz.ratio, score_cutoff=FUZZY_CUTOFF
        )
        if best is not None:
            return SponsorMatch(True, "fuzzy", round(float(best[1]), 1), str(best[0]))
    return SponsorMatch(False, "none", 0.0)


_NOT_OFFERED = re.compile(
    r"\b(?:no|without)\s+(?:\w+\s+){0,2}sponsorship"
    r"|\b(?:not|never|unable\s+to|cannot|can't|can\s*not)\s+(?:be\s+able\s+to\s+)?"
    r"(?:offer|provide|support|sponsor)\w*\s+(?:\w+\s+){0,3}(?:sponsorship|visas?)\b"
    r"|\bsponsorship\s+(?:is\s+)?(?:not|un)\s*(?:available|offered|provided)"
    r"|\b(?:not|unable)\s+(?:able\s+)?to\s+sponsor\b",
    re.IGNORECASE,
)
_OFFERED = re.compile(
    r"\b(?:visa\s+)?sponsorship\s+(?:is\s+|may\s+be\s+|can\s+be\s+)?(?:available|offered|provided)"
    r"|\b(?:we|will|can|able\s+to)\s+(?:offer|provide|sponsor)\w*\s+(?:\w+\s+){0,3}"
    r"(?:sponsorship|visa)\b"
    r"|\bsponsor\s+(?:a\s+|your\s+)?(?:skilled\s+worker\s+)?visa\b",
    re.IGNORECASE,
)
_CITIZENS_ONLY = re.compile(
    r"\b(?:british|uk)\s+(?:citizens?|nationals?)\s+only\b"
    r"|\bmust\s+be\s+(?:a\s+)?(?:british|uk)\s+(?:citizen|national)\b"
    r"|\bonly\s+(?:british|uk)\s+(?:citizens?|nationals?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TextSponsorship:
    """Signals read from the posting text only; None means the text says nothing."""

    offers_sponsorship: bool | None
    citizens_only: bool | None


def text_sponsorship(text: str) -> TextSponsorship:
    """Read sponsorship statements; an explicit refusal beats a mention of sponsoring."""
    body = text[:MAX_SCAN_CHARS]
    if _NOT_OFFERED.search(body):
        offers: bool | None = False
    else:
        offers = True if _OFFERED.search(body) else None
    return TextSponsorship(offers, True if _CITIZENS_ONLY.search(body) else None)
