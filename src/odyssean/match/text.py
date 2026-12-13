"""Text builders for embedding and reranking (FR-17, FR-18).

Both builders are pure and deterministic: the same input gives the same text and hash. Job text
uses title, skill labels and a capped description excerpt; company, location and pay stay out so
they cannot sway similarity. CV text comes only from the redacted `ScoringView`, and
preferences (filters) are not part of it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Final

from odyssean.domain.job import Job
from odyssean.profile.models import ScoringView
from odyssean.profile.scoring_view import scoring_stage

MAX_EXCERPT_CHARS: Final = 1_500
MAX_CV_CHARS: Final = 6_000
THIN_POSTING_CHARS: Final = 200
_ROLE_DESCRIPTION_CHARS: Final = 400


@dataclass(frozen=True)
class JobText:
    text: str
    content_hash: str
    thin_posting: bool


@dataclass(frozen=True)
class CvText:
    text: str
    content_hash: str


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def truncate_words(text: str, limit: int) -> str:
    """Collapse whitespace, then cut to at most `limit` characters on a word boundary."""
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    cut = collapsed[:limit]
    if collapsed[limit] != " " and " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip()


def job_text(posting: Job) -> JobText:
    """Title, skills and a capped excerpt of the description."""
    excerpt = truncate_words(posting.description_text, MAX_EXCERPT_CHARS)
    parts = [posting.title]
    if posting.skills:
        parts.append("Skills: " + ", ".join(skill.label for skill in posting.skills))
    if excerpt:
        parts.append(excerpt)
    text = "\n".join(parts)
    return JobText(text, content_hash(text), len(excerpt) < THIN_POSTING_CHARS)


def _cv_lines(view: ScoringView) -> list[str]:
    lines = [view.summary] if view.summary else []
    for role in view.roles:
        lines.append(f"{role.title}, {role.employer}")
        if role.description:
            lines.append(truncate_words(role.description, _ROLE_DESCRIPTION_CHARS))
    if view.skills:
        lines.append("Skills: " + ", ".join(s.skill.label for s in view.skills))
    for edu in view.education:
        lines.append(", ".join(p for p in (edu.degree, edu.institution) if p))
    return lines


@scoring_stage
def cv_text(view: ScoringView) -> CvText:
    """Summary, roles, skills and education from the redacted view, capped at `MAX_CV_CHARS`."""
    kept: list[str] = []
    used = 0
    for line in _cv_lines(view):
        line = " ".join(line.split())
        if used + len(line) + 1 > MAX_CV_CHARS:
            break
        kept.append(line)
        used += len(line) + 1
    text = "\n".join(kept)
    return CvText(text, content_hash(text))
