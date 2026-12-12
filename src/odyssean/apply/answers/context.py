"""`AnswerContext` (FR-16; AC-16; T-51): the only profile content an answer prompt may carry.

It is built from the redacted SPEC-002 `ScoringView` (FR-26) and nothing else, so it has no
identity fields and no `user_facts`: the view has no field for either, and the builder only reads
its summary, roles, skills and education. The job excerpt is untrusted page text (FR-33); it is
capped and fenced so that it reads as data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from odyssean.profile.models import RedactedEducation, RedactedRole, ScoringView

MAX_JOB_EXCERPT_CHARS: Final = 2000
FENCE_OPEN: Final = "<<<JOB_POSTING_UNTRUSTED_DATA"
FENCE_CLOSE: Final = "JOB_POSTING_UNTRUSTED_DATA>>>"
_FENCE_MARKS: Final = re.compile(r"<<<|>>>|JOB_POSTING_UNTRUSTED_DATA")
_CONTROL: Final = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass(frozen=True)
class ContextSnippet:
    """One citable piece of profile text; `snippet_id` is what an answer cites."""

    snippet_id: str
    text: str


@dataclass(frozen=True)
class AnswerContext:
    snippets: tuple[ContextSnippet, ...]
    job_excerpt: str

    def resolve(self, snippet_id: str) -> ContextSnippet | None:
        return next((s for s in self.snippets if s.snippet_id == snippet_id), None)

    @property
    def fenced_job_excerpt(self) -> str:
        return f"{FENCE_OPEN}\n{self.job_excerpt}\n{FENCE_CLOSE}"

    def render_profile(self) -> str:
        return "\n".join(f"[{s.snippet_id}] {s.text}" for s in self.snippets)


def sanitise_job_excerpt(text: str, limit: int = MAX_JOB_EXCERPT_CHARS) -> str:
    """Cap and neutralise page text: control characters and fence markers are removed."""
    cleaned = _FENCE_MARKS.sub("", _CONTROL.sub(" ", text))
    return " ".join(cleaned.split())[:limit]


def _role_text(role: RedactedRole) -> str:
    span = f"{role.start} to {role.end or 'present'}"
    parts = [f"{role.title} at {role.employer} ({span})"]
    if role.description:
        parts.append(role.description)
    return ". ".join(parts)


def _education_text(item: RedactedEducation) -> str:
    return f"{item.degree} at {item.institution}" if item.degree else item.institution


def build_answer_context(view: ScoringView, job_excerpt: str = "") -> AnswerContext:
    """Build the context from a redacted view; nothing else about the candidate gets in."""
    snippets: list[ContextSnippet] = []
    if view.summary:
        snippets.append(ContextSnippet("summary", view.summary))
    snippets.extend(ContextSnippet(f"role:{i}", _role_text(r)) for i, r in enumerate(view.roles))
    skills = sorted({s.skill.label for s in view.skills})
    snippets.extend(ContextSnippet(f"skill:{label}", label) for label in skills)
    snippets.extend(
        ContextSnippet(f"education:{i}", _education_text(e)) for i, e in enumerate(view.education)
    )
    return AnswerContext(tuple(snippets), sanitise_job_excerpt(job_excerpt))
