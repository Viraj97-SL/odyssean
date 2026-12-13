"""Date ranges as CVs write them, to month precision (FR-3, FR-14, C25). Stdlib only, no model.

`find_date_range` locates the first valid range in a line: `Mar 2021 - Present`, `03/2021 to
01/2023`, `2021-03 - 2023-01`, `2021/03 - 2023/01`, `2019 - 2021`. Month names, numeric months and
ISO months are understood, as are full dates (`01/06/2021`, `01.06.2021`, `1 June 2021`,
`June 1, 2021`; day first wins whenever the reading is ambiguous, because the tool is for UK CVs,
and month first is used only when the day-first reading is impossible) and open-ended ranges
(`Present`, `Current`, `Now`, `Ongoing`, `To date`). Year-only points are accepted but flagged
`approximate`: a start becomes January and an end December, so a consumer never mistakes the
guess for a stated month. A range whose end precedes its start is not a range (the parser keeps
looking).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

_MONTH_NAMES: Final = [
    "jan",
    "feb",
    "mar",
    "apr",
    "may",
    "jun",
    "jul",
    "aug",
    "sep",
    "oct",
    "nov",
    "dec",
]  # three-letter prefixes
_NAME: Final = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_YEAR: Final = r"(?:19|20)\d{2}"
_ORDINAL: Final = r"(?:st|nd|rd|th)?"
_NUM: Final = r"\d{1,2}"
_POINT: Final = (
    rf"(?:(?P<{{p}}fd>{_NUM})[/.](?P<{{p}}fm>{_NUM})[/.](?P<{{p}}fy>{_YEAR})(?!\d)"  # 01/06/2021
    rf"|(?P<{{p}}dd>{_NUM}){_ORDINAL}\s+(?P<{{p}}dname>{_NAME})\.?,?\s+(?P<{{p}}dy>{_YEAR})"
    rf"|(?P<{{p}}wname>{_NAME})\.?\s+(?P<{{p}}wd>{_NUM}){_ORDINAL},?\s+(?P<{{p}}wy>{_YEAR})"
    rf"|(?P<{{p}}iy>{_YEAR})[-/.](?P<{{p}}im>0[1-9]|1[0-2])(?!\d)"  # 2021-03, 2021/03, 2021.03
    rf"|(?P<{{p}}name>{_NAME})\.?,?\s+(?P<{{p}}ny>{_YEAR})"  # Mar 2021
    rf"|(?P<{{p}}nm>0?[1-9]|1[0-2])\s*[/.]\s*(?P<{{p}}my>{_YEAR})"  # 03/2021
    rf"|(?P<{{p}}yy>{_YEAR}))"  # 2021
)
_POINT_A: Final = _POINT.replace("{p}", "a_")
_POINT_B: Final = _POINT.replace("{p}", "b_")
_OPEN: Final = r"(?:present|current(?:ly)?|now|ongoing|to\s+date|date)"
_SEPARATOR: Final = r"\s*(?:-|–|—|to|until|till)\s*"
_RANGE: Final = re.compile(
    rf"(?<![\w/])(?:{_POINT_A})(?:{_SEPARATOR})"
    rf"(?:{_POINT_B}|(?P<open>{_OPEN}))(?![\w])",
    re.IGNORECASE,
)
_SINGLE_YEAR: Final = re.compile(rf"(?<![\w/-])(?P<year>{_YEAR})(?![\w/-])")
_MONTH_INDEX: Final = {name: index + 1 for index, name in enumerate(_MONTH_NAMES)}


@dataclass(frozen=True)
class DateRange:
    """A parsed range. `start` and `end` are `YYYY-MM`; `end` is None while the range is open."""

    start: str
    end: str | None
    start_year: int
    end_year: int | None
    approximate: bool  # a year-only point was given a month
    begin: int  # character range of the match within the line
    finish: int


_MAX_DAY: Final = 31
_MAX_MONTH: Final = 12


def _numeric_date(first: int, second: int) -> int | None:
    """The month of `first/second/year`: day first when that is possible, else month first."""
    if 1 <= second <= _MAX_MONTH and 1 <= first <= _MAX_DAY:
        return second
    if 1 <= first <= _MAX_MONTH and 1 <= second <= _MAX_DAY:
        return first
    return None


def _written_month(name: str) -> int:
    return _MONTH_INDEX[name[:3].lower()]


def _full_date(groups: dict[str, str | None], prefix: str) -> tuple[int, int] | None:
    """(year, month) of a full-date point (month 0 when impossible), None for other shapes."""
    if groups[f"{prefix}fy"]:
        month = _numeric_date(int(groups[f"{prefix}fd"] or 0), int(groups[f"{prefix}fm"] or 0))
        return (int(groups[f"{prefix}fy"] or 0), month) if month else (0, 0)
    if groups[f"{prefix}dy"]:
        return int(groups[f"{prefix}dy"] or 0), _written_month(groups[f"{prefix}dname"] or "")
    if groups[f"{prefix}wy"]:
        return int(groups[f"{prefix}wy"] or 0), _written_month(groups[f"{prefix}wname"] or "")
    return None


def _point(match: re.Match[str], prefix: str, *, is_end: bool) -> tuple[int, int, bool] | None:
    groups = match.groupdict()
    if (full := _full_date(groups, prefix)) is not None:
        return (full[0], full[1], False) if full[1] else None
    if groups[f"{prefix}iy"]:
        return int(groups[f"{prefix}iy"]), int(groups[f"{prefix}im"]), False
    if groups[f"{prefix}ny"]:
        return int(groups[f"{prefix}ny"]), _written_month(groups[f"{prefix}name"]), False
    if groups[f"{prefix}my"]:
        return int(groups[f"{prefix}my"]), int(groups[f"{prefix}nm"]), False
    if groups[f"{prefix}yy"]:
        return int(groups[f"{prefix}yy"]), 12 if is_end else 1, True
    return None


def _month(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


def _as_range(match: re.Match[str]) -> DateRange | None:
    first = _point(match, "a_", is_end=False)
    if first is None:
        return None
    start_year, start_month, approximate = first
    start = _month(start_year, start_month)
    if match.group("open"):
        return DateRange(start, None, start_year, None, approximate, match.start(), match.end())
    last = _point(match, "b_", is_end=True)
    if last is None:
        return None
    end_year, end_month, end_approx = last
    end = _month(end_year, end_month)
    if end < start:
        return None
    return DateRange(
        start, end, start_year, end_year, approximate or end_approx, match.start(), match.end()
    )


def find_date_range(line: str, *, allow_single_year: bool = False) -> DateRange | None:
    """The first valid date range in `line`; optionally a lone year (as `start == end` year)."""
    for match in _RANGE.finditer(line):
        found = _as_range(match)
        if found is not None:
            return found
    if allow_single_year and (single := _SINGLE_YEAR.search(line)):
        year = int(single.group("year"))
        return DateRange(
            _month(year, 1), _month(year, 12), year, year, True, single.start(), single.end()
        )
    return None
