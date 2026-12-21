"""Cells of a skills list or skills table (FR-13). Stdlib only, no model.

A skills section is a list (`Python, SQL`), a set of bulleted groups under a label, or a table
whose rows read `Python | Advanced | 6 years`. `split_cells` cuts a line into its cells, and
`skill_text` gives the skill of a cell: a level, a number of years, a rating or a column header
is not a skill, and a rating that follows the skill in the same cell (`Python (Advanced)`,
`SQL - 8 years`, `Spark: 3/5`) is cut off. Only the tail of a cell is ever removed, so the label
that is kept is still a verbatim quote of the CV.
"""

from __future__ import annotations

import re
from typing import Final

SEPARATOR: Final = re.compile(r"[,;|\u2022\u00b7\t]| {2,}")
_LEVEL: Final = (
    r"(?:advanced|intermediate|beginner|basic|expert|proficient|competent|novice|familiar"
    r"|fluent|strong|good|excellent|working\s+knowledge)"
)
_YEARS: Final = r"(?:\d{1,2}\s*\+?\s*(?:years?|yrs?)(?:\s+experience)?)"
_MARKS: Final = r"(?:\d{1,2}\s*/\s*\d{1,2}|[\u2605\u2606\u25cf\u25cb\u25a0\u25a1]+)"
_HEADER: Final = (
    r"(?:skills?|level|years?|yrs|proficiency|rating|competenc[ey]|experience"
    r"|years\s+of\s+experience)"
)
_NOT_A_SKILL: Final = re.compile(
    rf"^(?:{_LEVEL}|{_YEARS}|{_MARKS}|{_HEADER}|\d{{1,2}}\s*\+?)$", re.IGNORECASE
)
_RATING_TAIL: Final = re.compile(
    rf"(?:\s*[-\u2013\u2014:]\s*(?:{_LEVEL}|{_YEARS}|{_MARKS}|\d{{1,2}}\s*\+?)"
    rf"|\s*[(\[]\s*(?:{_LEVEL}|{_YEARS}|{_MARKS})\s*[)\]]"
    rf"|\s+(?:{_YEARS}|{_MARKS}))\s*$",
    re.IGNORECASE,
)


def skill_text(cell: str) -> str:
    """The skill a cell names, without a trailing rating; empty when the cell is no skill."""
    text = cell.strip()
    while text and (tail := _RATING_TAIL.search(text)) is not None:
        text = text[: tail.start()].rstrip()
    return "" if _NOT_A_SKILL.match(text) else text


def has_separator(line: str) -> bool:
    """True when the line holds more than one cell."""
    return SEPARATOR.search(line.strip()) is not None


def split_cells(line: str) -> list[tuple[str, int]]:
    """Each skill of `line` with its offset in the line (separators and ratings removed)."""
    cells: list[tuple[str, int]] = []
    start = 0
    for stop, resume in [
        *((m.start(), m.end()) for m in SEPARATOR.finditer(line)),
        (len(line),) * 2,
    ]:
        part = line[start:stop]
        label = skill_text(part)
        if label:
            cells.append((label, start + part.index(label)))
        start = resume
    return cells
