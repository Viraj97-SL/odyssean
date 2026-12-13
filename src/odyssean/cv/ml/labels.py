"""Line and token labels derived from the synthetic generators' truth files (EXP-018).

A CV's `.truth.json` holds the persona's name, contact values, roles (title, employer, dates,
bullets), education and skills; the generators know which heading strings they draw. Labels come
from those, never from the rule parser's output, so a model trained on them is not a copy of the
rules. The heading vocabulary below is read off `scripts/cvgen` (every `para("...", HEAD)` and
heading bar) and is deliberately separate from `cv.sections.HEADING_ALIASES`.

Line classes: `H_<section>` for a heading, `ROLE_HEADER`, `EDU_HEADER`, `DATE`, `BULLET`,
`CONTACT`, `NAME`, `OTHER`. A label is a best match of the line's words against the truth, so it
can be wrong on a line that is wrapped over three lines; the downstream parser scores (not the
line accuracy) are the measure that matters.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Final

from odyssean.cv.dates import find_date_range

GENERATOR_HEADINGS: Final[dict[str, str]] = {
    "summary": "summary", "profile": "summary", "personal summary": "summary",
    "experience": "experience", "professional experience": "experience",
    "work history": "experience", "work experience": "experience",
    "education": "education", "education and training": "education",
    "skills": "skills", "key skills": "skills", "technical skills": "skills",
    "referees": "referees", "references": "referees",
}  # fmt: skip
HEADING_CLASSES: Final = tuple(f"H_{k}" for k in sorted(set(GENERATOR_HEADINGS.values())))
CLASSES: Final = (
    *HEADING_CLASSES, "ROLE_HEADER", "EDU_HEADER", "DATE", "BULLET", "CONTACT", "NAME", "OTHER",
)  # fmt: skip
_NON_ALNUM: Final = re.compile(r"[^\w]+", re.UNICODE)
_CONTACT_TYPES: Final = frozenset(
    {"email", "phone", "postcode", "address", "linkedin", "ni_number"}
)
_MAX_HEADING_WORDS: Final = 5
_FILLER: Final = frozenset(
    {"at", "and", "of", "the", "for", "in", "a", "present", "to", "until", "current", "now",
     "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
     "january", "february", "march", "april", "june", "july", "august", "september", "october",
     "november", "december"}
)  # fmt: skip
_NON_NAME_MARKS: Final = re.compile(r"[@/]|\d|https?:|www\.", re.IGNORECASE)
_MIN_BULLET_WORDS: Final = 2


def words(text: str) -> list[str]:
    """Case-folded alphanumeric words of `text`."""
    return [w for w in _NON_ALNUM.sub(" ", text.casefold()).split() if w]


def _key(text: str) -> str:
    return " ".join(words(text))


@dataclass(frozen=True)
class _Truth:
    name_words: frozenset[str]
    contact_keys: tuple[str, ...]
    role_words: tuple[frozenset[str], ...]
    edu_words: tuple[frozenset[str], ...]
    bullet_words: tuple[frozenset[str], ...]


def _truth(truth: dict[str, Any]) -> _Truth:
    identity = truth.get("identity", {})
    contacts = [c["value"] for c in truth.get("canaries", []) if c["type"] in _CONTACT_TYPES]
    contacts += [identity[k] for k in ("email", "phone", "postcode", "address") if identity.get(k)]
    roles = truth.get("roles", [])
    edu = truth.get("education", [])
    return _Truth(
        name_words=frozenset(words(identity.get("name") or "")),
        contact_keys=tuple(k for k in (_key(c) for c in contacts) if k),
        role_words=tuple(frozenset(words(f"{r['title']} {r['employer']}")) for r in roles),
        edu_words=tuple(
            frozenset(words(f"{e['institution']} {e.get('degree') or ''}")) for e in edu
        ),
        bullet_words=tuple(frozenset(words(b)) for r in roles for b in r.get("bullets", [])),
    )


def _heading_class(line: str) -> str | None:
    """`H_<kind>` when the line is a generator heading, alone, with a colon, or fused with its
    first content line (a label column read on the row of its content)."""
    key = _key(line.split(":")[0]) if ":" in line else _key(line)
    kind = GENERATOR_HEADINGS.get(key)
    if kind is not None:
        return f"H_{kind}"
    tokens = key.split()
    for count in range(min(_MAX_HEADING_WORDS, len(tokens) - 1), 0, -1):
        kind = GENERATOR_HEADINGS.get(" ".join(tokens[:count]))
        if kind is not None and line[:1].isupper():
            return f"H_{kind}"  # a label column fused with the first line of its content
    return None


def _non_date_words(line: str) -> list[str]:
    """Words of the line without dates, month names and joiners (`at`, `and`, `of`)."""
    found = find_date_range(line, allow_single_year=True)
    rest = f"{line[: found.begin]} {line[found.finish :]}" if found else line
    return [w for w in words(rest) if w not in _FILLER and not w.isdigit()]


def _subset_of(line_words: Sequence[str], pools: Sequence[frozenset[str]]) -> bool:
    return bool(line_words) and any(set(line_words) <= pool for pool in pools)


def _is_contact(key: str, truth: _Truth) -> bool:
    return any(c in key or (len(key) >= 4 and key in c) for c in truth.contact_keys)


def label_lines(lines: Sequence[str], truth: dict[str, Any]) -> list[str]:
    """One class per non-empty line of the parser's text, from the truth of the same CV."""
    known = _truth(truth)
    out: list[str] = []
    seen_heading = False
    for line in lines:
        heading = _heading_class(line)
        if heading is not None:
            seen_heading = True
            out.append(heading)
            continue
        out.append(_content_class(line, known, seen_heading))
    return out


def _content_class(line: str, truth: _Truth, seen_heading: bool) -> str:
    key = _key(line)
    line_words = words(line)
    rest = _non_date_words(line)
    in_header = not seen_heading and truth.name_words and line_words
    if in_header and not _NON_NAME_MARKS.search(line):
        close = len(line_words) <= len(truth.name_words) + 6
        if set(line_words) <= truth.name_words or (truth.name_words <= set(line_words) and close):
            return "NAME"
    if _is_contact(key, truth):
        return "CONTACT"
    if find_date_range(line, allow_single_year=True) and not rest:
        return "DATE"
    if _subset_of(rest, truth.edu_words):
        return "EDU_HEADER"
    if _subset_of(rest, truth.role_words) and len(rest) >= 1:
        return "ROLE_HEADER"
    if len(line_words) >= _MIN_BULLET_WORDS and _subset_of(line_words, truth.bullet_words):
        return "BULLET"
    return "OTHER"


def is_heading_class(label: str) -> bool:
    return label.startswith("H_")
