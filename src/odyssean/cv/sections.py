"""Deterministic CV section splitting (FR-3, FR-5, C24). Stdlib only, no model.

A heading is a short line whose letters match an entry of `HEADING_ALIASES` after lower-casing
and removing punctuation, optionally followed by a colon and the start of the body
(`Skills: Python, SQL`). A capitalised heading may also open a line that carries its first content
(`Work experience 01/06/2021 - Present`, a label column read on the row of its content); a job
title or sentence that merely starts with a heading word (`Education Officer`) is not one.
Offsets are into the text given, which should still contain its line breaks;
`NormalisedText.to_normalised` converts them for span verification (FR-4). A referee
section is dropped (FR-5): its text is in no section and the drop is reported.

UK CVs carry sections the profile has no field for (interests, training, memberships, voluntary
work, publications, grants, teaching). Their headings are known as kind `other`: they end the
section before them and their text is in no section, so a hobby is never read as a skill. An
`other` heading never fuses with content, and the ones that also occur as a label inside a role
(`Training: ...`) count only when the heading stands alone on its line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal, cast

from odyssean.cv.dates import find_date_range
from odyssean.cv.hooks import ABSTAIN, NOT_A_HEADING, CvHooks, active_hooks
from odyssean.cv.titles import TITLE_NOUNS

SectionKind = Literal["summary", "experience", "education", "skills", "projects"]
HeadingKind = SectionKind | Literal["referees", "other"]

_ALIAS_GROUPS: Final[dict[HeadingKind, tuple[str, ...]]] = {
    "summary": (
        "summary", "professional summary", "personal summary", "profile", "personal profile",
        "professional profile", "about me", "about", "objective", "career objective",
        "personal statement", "professional statement", "career summary", "career profile",
        "career overview", "executive summary", "profile summary", "summary profile", "overview",
        "introduction", "personal objective",
    ),
    "experience": (
        "experience", "work experience", "professional experience", "employment",
        "employment history", "work history", "career history", "relevant experience",
        "employment record", "employment experience", "professional history", "career to date",
        "relevant work experience", "professional background", "previous employment",
        "other employment", "other experience", "additional experience", "earlier career",
        "academic appointments", "appointments", "positions held", "research experience",
        "industry experience", "commercial experience", "contract history", "work placements",
        "placements", "internships", "career history and achievements",
        "experience and achievements",
    ),
    "education": (
        "education", "academic background", "qualifications", "education and training",
        "education and qualifications", "academic qualifications", "education history",
        "academic history", "academic record", "professional qualifications",
        "education and professional qualifications", "academic and professional qualifications",
        "qualifications and training", "training and qualifications",
        "education and certifications",
    ),
    "skills": (
        "skills", "technical skills", "key skills", "core skills", "skills and technologies",
        "technologies", "tools and technologies", "core competencies", "key competencies",
        "it skills", "skills profile", "skills summary", "skills matrix", "areas of expertise",
        "technical expertise", "technical proficiencies", "skills and competencies",
        "key skills and competencies", "skills and abilities", "professional skills",
        "relevant skills", "additional skills",
    ),
    "projects": ("projects", "selected projects", "personal projects", "key projects"),
    "referees": (
        "references", "reference", "referees", "referee", "references available on request",
        "references available upon request",
    ),
    "other": (
        "interests", "hobbies", "hobbies and interests", "interests and hobbies",
        "personal interests", "interests and activities", "activities and interests",
        "extracurricular activities", "voluntary work", "voluntary experience", "volunteering",
        "volunteer work", "volunteer experience", "community involvement", "additional information",
        "other information", "further information", "training", "training and development",
        "training courses", "professional development", "continuing professional development",
        "cpd", "courses", "certifications", "certificates", "licences and certifications",
        "professional memberships", "memberships", "professional affiliations", "affiliations",
        "professional bodies", "publications", "selected publications", "conference presentations",
        "presentations", "grants", "grants and funding", "funding", "research grants", "teaching",
        "teaching experience", "research interests", "awards", "honours and awards",
        "awards and honours", "positions of responsibility",
    ),
}  # fmt: skip
_LINE_ONLY: Final = frozenset(
    {
        "training",
        "courses",
        "certifications",
        "certificates",
        "memberships",
        "publications",
        "presentations",
        "grants",
        "funding",
        "teaching",
        "awards",
        "affiliations",
    }
)  # also a label inside a role or an education entry (`Awards: ...`): a heading only when alone
_DATED_MEANS_EXPERIENCE: Final = frozenset(
    {"career summary", "career overview", "career profile", "professional background"}
)  # a profile paragraph in most CVs, a list of dated roles in some
_MIN_DATED_LINES: Final = 2
_REFERENCES_STATEMENT: Final = re.compile(
    r"^\s*refere(?:nces?|es?)\b[^.\n]{0,40}\b(?:on|upon)\s+request\s*\.?\s*$", re.IGNORECASE
)  # `References are available on request`, in any wording
HEADING_ALIASES: Final[dict[str, HeadingKind]] = {
    alias: kind for kind, aliases in _ALIAS_GROUPS.items() for alias in aliases
}
_NON_ALNUM: Final = re.compile(r"[^a-z0-9]+")
_FUSABLE: Final = frozenset(
    alias for alias, kind in HEADING_ALIASES.items() if kind != "other"
) - {"about", "reference", "technologies", "overview", "introduction", "appointments",
     "placements", "internships"}  # fmt: skip
_MAX_ALIAS_WORDS: Final = 5
_SHORT_TITLE_WORDS: Final = (
    3  # `Education Officer`: a title of this many words is a job, not a body
)
_JOINERS: Final = frozenset({"at", "@", "|", "-", "\u2013", "\u2014", "for"})
_SHORT_TITLE_LEADS: Final = frozenset({"in", "of", "for", "and", "with", "at", "to", "the"})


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


def is_heading_line(line: str) -> bool:
    """True when the whole line is a known section heading (any kind, decoration ignored)."""
    return HEADING_ALIASES.get(_key(line)) is not None


def _fused_heading(line: str, line_start: int) -> _Heading | None:
    """A capitalised heading at the start of `line`, followed by its first line of content."""
    words = list(re.finditer(r"\S+", line))
    if not words or not words[0].group()[0].isupper():
        return None
    for count in range(min(_MAX_ALIAS_WORDS, len(words) - 1), 0, -1):
        head = line[: words[count - 1].end()]
        rest = line[words[count - 1].end() :].strip()
        if _key(head) not in _FUSABLE or not _reads_as_content(rest):
            continue
        return _Heading(HEADING_ALIASES[_key(head)], head, line_start, line_start + len(head))
    return None


def _reads_as_content(rest: str) -> bool:
    """True when `rest` can be the first line of a section body rather than the rest of a title
    or sentence: it starts with a digit or a capital, and is not a short run of title words."""
    if not rest or not (rest[0].isdigit() or rest[0].isupper()):
        return False
    words = rest.split()
    return words[0].casefold() not in _SHORT_TITLE_LEADS and not _opens_a_job_title(words)


def _opens_a_job_title(words: list[str]) -> bool:
    """`Officer, Northwind Council ...` or `Manager at Foo`: a title, not a body's first line."""
    first = words[0].casefold().rstrip(",;")
    if first not in TITLE_NOUNS:
        return False
    return len(words) <= _SHORT_TITLE_WORDS or words[0][-1] in ",;" or words[1] in _JOINERS


def _inline_kind(head: str, tail: str) -> HeadingKind | None:
    """The kind of `Heading: first content`, None when the colon is not after such a heading."""
    key = _key(head)
    if not _NON_ALNUM.sub("", tail.lower()) or key in _LINE_ONLY:
        return None
    return HEADING_ALIASES.get(key)


def _match_line(line: str, line_start: int) -> _Heading | None:
    if _REFERENCES_STATEMENT.match(line):
        return _Heading("referees", line.strip(), line_start, line_start + len(line))
    head, colon, tail = line.partition(":")
    if colon and (kind := _inline_kind(head, tail)):
        return _Heading(kind, head.strip(), line_start, line_start + len(head) + 1)
    kind = HEADING_ALIASES.get(_key(line))
    if kind is None:
        return _fused_heading(line, line_start)
    return _Heading(kind, line.strip(), line_start, line_start + len(line))


def _hooked(hooks: CvHooks, line: str, position: int, rule: _Heading | None) -> _Heading | None:
    """The rule's heading, overruled by an opt-in hook (EXP-018) that has an opinion."""
    vote = hooks.heading(position, line)
    if vote == ABSTAIN:
        return rule
    if vote == NOT_A_HEADING:
        return None
    if rule is not None and rule.kind == vote:
        return rule  # keeps the body start of a heading fused with its first line
    return _Heading(cast("HeadingKind", vote), line.strip(), position, position + len(line))


def _headings(text: str) -> list[_Heading]:
    found: list[_Heading] = []
    position = 0
    hooks = active_hooks()
    for line in text.split("\n"):
        heading = _match_line(line, position)
        if hooks is not None:
            heading = _hooked(hooks, line, position, heading)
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


def _body_kind(heading: _Heading, body: str) -> HeadingKind:
    """`Career Summary` over dated lines is the experience section, otherwise the kind as given."""
    if _key(heading.text) not in _DATED_MEANS_EXPERIENCE:
        return heading.kind
    dated = sum(1 for line in body.split("\n") if find_date_range(line) is not None)
    return "experience" if dated >= _MIN_DATED_LINES else heading.kind


def split_sections(text: str) -> SplitResult:
    """Split `text` into sections by heading; referee sections are dropped and reported, and
    sections the profile has no field for (`other`) are left out without a report."""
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
        kind = _body_kind(heading, text[start:end])
        if kind == "other" or kind == "referees":
            continue
        sections.append(Section(kind, heading.text, start, end))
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
