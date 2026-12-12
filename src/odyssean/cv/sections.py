"""Deterministic CV section splitting (FR-3, FR-5, C24). Stdlib only, no model.

A heading is a short line whose letters match an entry of `HEADING_ALIASES` after lower-casing
and removing punctuation, optionally followed by a colon and the start of the body
(`Skills: Python, SQL`). Offsets are into the text given, which should still contain its line
breaks; `NormalisedText.to_normalised` converts them for span verification (FR-4). A referee
section is dropped (FR-5): its text is in no section and the drop is reported.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal

SectionKind = Literal["summary", "experience", "education", "skills", "projects"]
HeadingKind = SectionKind | Literal["referees"]

_ALIAS_GROUPS: Final[dict[HeadingKind, tuple[str, ...]]] = {
    "summary": (
        "summary", "professional summary", "personal summary", "profile", "personal profile",
        "professional profile", "about me", "about", "objective", "career objective",
    ),
    "experience": (
        "experience", "work experience", "professional experience", "employment",
        "employment history", "work history", "career history", "relevant experience",
    ),
    "education": (
        "education", "academic background", "qualifications", "education and training",
        "education and qualifications", "academic qualifications",
    ),
    "skills": (
        "skills", "technical skills", "key skills", "core skills", "skills and technologies",
        "technologies", "tools and technologies", "core competencies",
    ),
    "projects": ("projects", "selected projects", "personal projects", "key projects"),
    "referees": (
        "references", "reference", "referees", "referee", "references available on request",
        "references available upon request",
    ),
}  # fmt: skip
HEADING_ALIASES: Final[dict[str, HeadingKind]] = {
    alias: kind for kind, aliases in _ALIAS_GROUPS.items() for alias in aliases
}
_NON_ALNUM: Final = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class Section:
    """A section's body as a half-open range of the given text, whitespace trimmed."""

    kind: SectionKind
    heading: str
    start: int
    end: int


@dataclass(frozen=True)
class SplitResult:
    preamble: tuple[int, int]  # name and contact lines before the first heading
    sections: tuple[Section, ...]
    dropped: tuple[str, ...]  # names of dropped sections, in order (`referees`)


@dataclass(frozen=True)
class _Heading:
    kind: HeadingKind
    text: str
    line_start: int
    body_start: int


def _key(text: str) -> str:
    return _NON_ALNUM.sub(" ", text.lower().replace("&", " and ")).strip()


def _match_line(line: str, line_start: int) -> _Heading | None:
    head, colon, tail = line.partition(":")
    if colon and _NON_ALNUM.sub("", tail.lower()) and (kind := HEADING_ALIASES.get(_key(head))):
        return _Heading(kind, head.strip(), line_start, line_start + len(head) + 1)
    kind = HEADING_ALIASES.get(_key(line))
    if kind is None:
        return None
    return _Heading(kind, line.strip(), line_start, line_start + len(line))


def _headings(text: str) -> list[_Heading]:
    found: list[_Heading] = []
    position = 0
    for line in text.split("\n"):
        heading = _match_line(line, position)
        if heading is not None:
            found.append(heading)
        position += len(line) + 1
    return found


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def split_sections(text: str) -> SplitResult:
    """Split `text` into sections by heading; referee sections are dropped and reported."""
    headings = _headings(text)
    first = headings[0].line_start if headings else len(text)
    sections: list[Section] = []
    dropped: list[str] = []
    for index, heading in enumerate(headings):
        stop = headings[index + 1].line_start if index + 1 < len(headings) else len(text)
        if heading.kind == "referees":
            dropped.append("referees")
            continue
        start, end = _trim(text, heading.body_start, stop)
        sections.append(Section(heading.kind, heading.text, start, end))
    return SplitResult(_trim(text, 0, first), tuple(sections), tuple(dropped))


def referee_ranges(text: str) -> list[tuple[int, int]]:
    """Character ranges (heading line start to the next heading or the end) of referee sections.

    The redactor removes these whole: a referee's name and contact details are third-party data
    (FR-8). Split and drop logic above uses the same headings, so the two always agree.
    """
    headings = _headings(text)
    ranges: list[tuple[int, int]] = []
    for index, heading in enumerate(headings):
        if heading.kind != "referees":
            continue
        stop = headings[index + 1].line_start if index + 1 < len(headings) else len(text)
        start, end = _trim(text, heading.line_start, stop)
        ranges.append((start, end))
    return ranges
