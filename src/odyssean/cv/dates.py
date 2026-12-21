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

UK short forms are read too: a two-digit year after an apostrophe (`Sep '21`), a range that
states its year once (`Mar - Sep 2022`), and seasons (`Autumn 2019 - Summer 2021`, or `Summer
2022` alone, which is the three months of that season). A season is always `approximate`.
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
_SEASON: Final = r"(?:spring|summer|autumn|fall|winter)"
_APOSTROPHE: Final = "['\u2018\u2019]"
_ORDINAL: Final = r"(?:st|nd|rd|th)?"
_NUM: Final = r"\d{1,2}"
_POINT: Final = (
    rf"(?:(?P<{{p}}fd>{_NUM})[/.](?P<{{p}}fm>{_NUM})[/.](?P<{{p}}fy>{_YEAR})(?!\d)"  # 01/06/2021
    rf"|(?P<{{p}}dd>{_NUM}){_ORDINAL}\s+(?P<{{p}}dname>{_NAME})\.?,?\s+(?P<{{p}}dy>{_YEAR})"
    rf"|(?P<{{p}}wname>{_NAME})\.?\s+(?P<{{p}}wd>{_NUM}){_ORDINAL},?\s+(?P<{{p}}wy>{_YEAR})"
    rf"|(?P<{{p}}iy>{_YEAR})[-/.](?P<{{p}}im>0[1-9]|1[0-2])(?!\d)"  # 2021-03, 2021/03, 2021.03
    rf"|(?P<{{p}}name>{_NAME})\.?,?\s+(?P<{{p}}ny>{_YEAR})"  # Mar 2021
    rf"|(?P<{{p}}sname>{_NAME})\.?,?\s*{_APOSTROPHE}(?P<{{p}}sy>\d{{2}})(?!\d)"  # Sep '21
    rf"|(?P<{{p}}season>{_SEASON})\s+(?P<{{p}}zy>{_YEAR})"  # Autumn 2019
    rf"|(?P<{{p}}nm>0?[1-9]|1[0-2])\s*[/.]\s*(?P<{{p}}my>{_YEAR})"  # 03/2021
    rf"|(?P<{{p}}yy>{_YEAR}))"  # 2021
)
_POINT_A: Final = _POINT.replace("{p}", "a_")
_POINT_B: Final = _POINT.replace("{p}", "b_")
_OPEN: Final = r"(?:present(?:\s+day)?|current(?:ly)?|now|ongoing|to\s+date|date|today)"
_SEPARATOR: Final = r"\s*(?:-|–|—|to|until|till)\s*"
_RANGE: Final = re.compile(
    rf"(?<![\w/])(?:{_POINT_A})(?:{_SEPARATOR})"
    rf"(?:{_POINT_B}|(?P<open>{_OPEN}))(?![\w])",
    re.IGNORECASE,
)
_SHARED_YEAR: Final = re.compile(  # `Mar - Sep 2022`: the year is written once
    rf"(?<![\w/])(?P<first>{_NAME})\.?(?:{_SEPARATOR})(?P<last>{_NAME})\.?,?\s+(?P<year>{_YEAR})"
    r"(?![\w])",
    re.IGNORECASE,
)
_LONE_SEASON: Final = re.compile(
    rf"(?<![\w/])(?P<season>{_SEASON})\s+(?P<year>{_YEAR})(?![\w])", re.IGNORECASE
)
_SINGLE_YEAR: Final = re.compile(rf"(?<![\w/-])(?P<year>{_YEAR})(?![\w/-])")
_SEASON_MONTHS: Final = {  # first and last month, and whether the last falls in the next year
    "spring": (3, 5, 0),
    "summer": (6, 8, 0),
    "autumn": (9, 11, 0),
    "fall": (9, 11, 0),
    "winter": (12, 2, 1),
}
_CENTURY_PIVOT: Final = 50  # `'49` is 2049, `'50` is 1950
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


def _short_year(digits: str) -> int:
    """The year of `'21`: this century below the pivot, the last one from it."""
    value = int(digits)
    return (2000 if value < _CENTURY_PIVOT else 1900) + value


def _season_point(season: str, year: int, *, is_end: bool) -> tuple[int, int, bool]:
    first, last, carry = _SEASON_MONTHS[season.lower()]
    return (year + carry, last, True) if is_end else (year, first, True)


def _point(match: re.Match[str], prefix: str, *, is_end: bool) -> tuple[int, int, bool] | None:
    groups = match.groupdict()
    if (full := _full_date(groups, prefix)) is not None:
        return (full[0], full[1], False) if full[1] else None
    if groups[f"{prefix}sy"]:
        return _short_year(groups[f"{prefix}sy"]), _written_month(groups[f"{prefix}sname"]), False
    if groups[f"{prefix}zy"]:
        return _season_point(groups[f"{prefix}season"], int(groups[f"{prefix}zy"]), is_end=is_end)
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


def _shared_year_range(match: re.Match[str]) -> DateRange | None:
    year = int(match.group("year"))
    first, last = _written_month(match.group("first")), _written_month(match.group("last"))
    if last < first:
        return None
    return DateRange(
        _month(year, first), _month(year, last), year, year, False, match.start(), match.end()
    )


def _lone_season(line: str) -> DateRange | None:
    """`Summer 2022` on its own: the three months of the season, flagged approximate."""
    match = _LONE_SEASON.search(line)
    if match is None:
        return None
    start_year, start_month, _ = _season_point(match["season"], int(match["year"]), is_end=False)
    end_year, end_month, _ = _season_point(match["season"], int(match["year"]), is_end=True)
    return DateRange(
        _month(start_year, start_month),
        _month(end_year, end_month),
        start_year,
        end_year,
        True,
        match.start(),
        match.end(),
    )


def _first_range(line: str) -> DateRange | None:
    """The valid range that starts first in `line`, of either written form."""
    found = [r for m in _RANGE.finditer(line) if (r := _as_range(m)) is not None]
    found += [r for m in _SHARED_YEAR.finditer(line) if (r := _shared_year_range(m)) is not None]
    return min(found, key=lambda r: r.begin) if found else None


def find_date_range(line: str, *, allow_single_year: bool = False) -> DateRange | None:
    """The first valid date range in `line`; optionally a lone year (as `start == end` year)."""
    found = _first_range(line) or _lone_season(line)
    if found is not None:
        return found
    if allow_single_year and (single := _SINGLE_YEAR.search(line)):
        year = int(single.group("year"))
        return DateRange(
            _month(year, 1), _month(year, 12), year, year, True, single.start(), single.end()
        )
    return None
