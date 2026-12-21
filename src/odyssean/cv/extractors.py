"""Rule extractors for roles and education (FR-3, FR-14, C25). Deterministic, no LLM, no network.

Both work on one section of the extracted text (from `cv.sections`) and return `Role` and
`Education` values whose `spans` are verified offsets into the normalised text, so `verify_profile`
(C27) keeps them. A role is anchored by its date range: the header (title and employer) is the
text left on the date line or the line above it, and every line below, up to the next role's
header, is its description (bullet glyphs are not part of a span, so the description is the
spans' quotes joined). Lines that cannot be understood are skipped with a warning, never guessed.

UK habits handled here: title and employer on separate lines around the date line (`Employer`
then `Title  dates`, or dates, title, employer on three lines), a band or grade in brackets after
the title (`(Band 7)` is no employer), a contract qualifier after the employer (`(6-month
contract)` is no part of its name), and a career break, which is reported and is not a role. In
education, a grade or classification between award and institution stays with the award (`BSc
(Hons) Physics, 2:1, ...`), and an award on the line under its institution is joined to it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

from odyssean.cv.dates import DateRange, find_date_range
from odyssean.cv.hooks import active_hooks
from odyssean.cv.offsets import NormalisedText
from odyssean.cv.sections import Section
from odyssean.cv.titles import is_title_like, title_comes_first
from odyssean.profile.models import Education, Role, SourceSpan

_BULLET: Final = re.compile(r"^\s*(?:[-*•‣◦⁃∙▪–—]|·)\s+")
_EDGE_PUNCTUATION: Final = " \t,;|-–—:()[]"
_MAX_HEADER_WORDS: Final = 8
_AT: Final = re.compile(r"\s+(?:at|@)\s+", re.IGNORECASE)
_SEPARATORS: Final = (" | ", " — ", " – ", " - ", ", ")
_BRACKETED: Final = re.compile(  # `Title (Employer)`
    r"^(?P<outer>[^()]+?)\s*\((?P<inner>[A-Z][^()]*)\)$"
)
_INSTITUTION: Final = re.compile(
    r"\b(?:universit\w*|college|school|institute|academy|polytechnic|conservatoire|sixth\s+form)\b",
    re.IGNORECASE,
)
_DEGREE: Final = re.compile(
    r"\b(?:b\.?sc|m\.?sc|b\.?a|m\.?a|b\.?eng|m\.?eng|mba|phd|dphil|bachelor\w*|master\w*|doctorate"
    r"|diploma|certificate|degree|a[- ]levels?|as[- ]levels?|o[- ]levels?|t[- ]levels?|gcses?"
    r"|hnd|hnc|pgce|pgcert|pgdip|llb|llm|btec|nvq|svq|mphil|mres|msci|mmath|mphys|mchem|b\.?ed"
    r"|mbbs|mbchb|highers?|baccalaureate|apprenticeship|foundation\s+degree)\b",
    re.IGNORECASE,
)
_GRADE_ONLY: Final = re.compile(  # `2:1`, `First Class Honours`, `Distinction`: never a place
    r"^(?:(?:first|upper|lower|second|third|class|honou?rs|hons|division|distinction|merit|pass"
    r"|with|predicted|expected|achieved|1st|2nd|3rd|2[:.][12]|2:i{1,2})[\s,()*:-]*)+$",
    re.IGNORECASE,
)
_PART_BREAK: Final = re.compile(r"\s[|\u2014\u2013-]\s|,\s")
_BREAK: Final = re.compile(
    r"^(?:career\s+(?:break|gap)|sabbatical|(?:maternity|paternity|parental|adoption|shared"
    r"\s+parental|garden(?:ing)?)\s+leave|gap\s+year|employment\s+gap|travelling"
    r"|full[- ]time\s+(?:carer|parent)|caring\s+responsibilities|unemployed)\b",
    re.IGNORECASE,
)
_BREAK_WARNING: Final = "a career break entry was skipped (it is not a role)"
_QUALIFIER_WORDS: Final = (
    r"\b(?:contract|contractor|permanent|temporary|temp|fixed[- ]term|ftc|part[- ]time"
    r"|full[- ]time|maternity\s+cover|secondment|interim|freelance|placement|internship"
    r"|seasonal|voluntary|remote|hybrid)\b"
)
_QUALIFIER: Final = re.compile(  # `Employer (6-month contract)`: no part of the employer's name
    rf"\s*\((?=[^()]*{_QUALIFIER_WORDS})[^()]*\)\s*$", re.IGNORECASE
)
_NOT_AN_EMPLOYER: Final = re.compile(  # `Analyst (Band 7)`, `Officer (HEO)`: a grade in brackets
    rf"^(?:(?:pay\s+|afc\s+)?(?:band|grade|level|point)\s*\w{{1,3}}|AA|AO|EO|HEO|SEO|SCS|G[67]"
    rf"|FY[12]|ST[1-8]|CT[1-3])$|{_QUALIFIER_WORDS}",
    re.IGNORECASE,
)
_HALF_EDGE: Final = " \t,;|-\u2013\u2014:"
_SENTENCE_END: Final = re.compile(r"\.\s*$")
_ABBREVIATION_END: Final = re.compile(r"\b(?:ltd|inc|plc|co|corp|llp)\.\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Extraction[T]:
    """Parsed items and the warnings about text that was skipped."""

    items: list[T] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Line:
    text: str
    start: int  # offset of `text` in the extracted text (leading and trailing space removed)
    end: int


def _lines(text: str, section: Section) -> list[_Line]:
    out: list[_Line] = []
    position = section.start
    for raw in text[section.start : section.end].split("\n"):
        stripped = raw.strip()
        if stripped:
            begin = position + (len(raw) - len(raw.lstrip()))
            out.append(_Line(stripped, begin, begin + len(stripped)))
        position += len(raw) + 1
    return out


def _span(norm: NormalisedText, start: int, end: int) -> SourceSpan | None:
    low, high = norm.to_normalised(start), norm.to_normalised(end)
    while low < high and norm.text[low] == " ":
        low += 1
    while high > low and norm.text[high - 1] == " ":
        high -= 1
    if low >= high:
        return None
    return SourceSpan(start=low, end=high, quote=norm.text[low:high])


def _spans(norm: NormalisedText, ranges: list[tuple[int, int]]) -> list[SourceSpan]:
    return [s for start, end in ranges if (s := _span(norm, start, end)) is not None]


def _split_dated(line: _Line) -> tuple[DateRange | None, str]:
    """The date range of a line and the text that remains around it."""
    found = find_date_range(line.text, allow_single_year=True)
    if found is None:
        return None, line.text
    rest = f"{line.text[: found.begin]} {line.text[found.finish :]}".strip(_EDGE_PUNCTUATION)
    if rest.count("(") > rest.count(")"):
        rest += ")"  # the edge strip took the bracket of `Title (Employer) 2020 - 2021`
    return found, re.sub(r"\s+", " ", rest)


def _split_pair(header: str) -> tuple[str, str] | None:
    """Split `A at B`, `A | B`, `A - B`, `A, B` or `A (B)` in two; None if there is no clean
    split. A bracket is the last resort, so `Engineer (contract), Acme` splits at the comma."""
    at = _AT.search(header)
    if at:
        return header[: at.start()].strip(), header[at.end() :].strip()
    for separator in _SEPARATORS:
        if separator in header:
            first, second = header.split(separator, 1)
            if first.strip() and second.strip():
                return first.strip(), second.strip()
    bracketed = _BRACKETED.match(header.strip())
    if bracketed is None or _NOT_AN_EMPLOYER.search(bracketed["inner"].strip()):
        return None
    return bracketed["outer"].strip(), bracketed["inner"].strip()


def _order(header: str, parts: tuple[str, str]) -> bool | None:
    """True when `header` reads title first, False when employer first, None when undecided."""
    if _AT.search(header):
        return True
    hooks = active_hooks()
    if hooks is not None and (verdict := hooks.title_first(header, *parts)) is not None:
        return verdict  # opt-in sequence tagger (EXP-018)
    return title_comes_first(*parts)


def _document_order(headers: list[str]) -> bool:
    """The order most roles of a document show; roles with no evidence of their own follow it
    (a document keeps one order), and title first when nothing decides."""
    votes = [
        verdict
        for header in headers
        if (parts := _split_pair(header)) is not None
        and (verdict := _order(header, parts)) is not None
    ]
    return votes.count(True) >= votes.count(False)


def _title_employer(header: str, default_title_first: bool = True) -> tuple[str, str] | None:
    """`(title, employer)` of a role header, using the evidence in the header and, when it
    has none, the order of the document."""
    parts = _split_pair(header)
    if parts is None:
        return None
    title_first = _order(header, parts)
    if title_first is None:
        title_first = default_title_first
    return parts if title_first else (parts[1], parts[0])


def _is_anchor(line: _Line) -> tuple[DateRange, str] | None:
    if _BULLET.match(line.text):
        return None
    found = find_date_range(line.text)
    if found is None:
        return None
    hooks = active_hooks()
    if hooks is not None and hooks.vetoes_anchor(line.start, line.text):
        return None  # opt-in line classifier says this is not a role header (EXP-018)
    _, rest = _split_dated(line)
    if len(rest.split()) > _MAX_HEADER_WORDS:
        return None  # a sentence that mentions years, not a role header
    return found, rest


def _strip_bullet(line: _Line) -> tuple[int, int]:
    match = _BULLET.match(line.text)
    shift = match.end() if match else 0
    return line.start + shift, line.end


@dataclass(frozen=True)
class _Entry:
    first: int  # index of the first header line (a header that wrapped spans two lines)
    header: int  # index of the last header line
    date: int  # index of the date line (may equal `header`)
    dates: DateRange
    header_text: str
    pair: tuple[str, str] | None = None  # title and employer read from two lines, as written
    is_break: bool = False  # a career break: it keeps its place between roles, but is no role


def _wraps_into_header(line: _Line) -> bool:
    """A plain line (no bullet, no dates) that may be the first half of a wrapped header."""
    return _BULLET.match(line.text) is None and find_date_range(line.text) is None


def _starts_with_date_only_line(lines: list[_Line]) -> bool:
    """True when the section opens on a line of dates alone: the document puts each date range
    above its header (`01/06/2021 - Present` then `Title at Employer`), a Europass habit."""
    anchor = _is_anchor(lines[0]) if lines else None
    return anchor is not None and not anchor[1]


def _reads_as_header_half(text: str) -> bool:
    """A short line that is no sentence: it may be the title or the employer of a role."""
    if len(text.split()) > _MAX_HEADER_WORDS:
        return False
    return _SENTENCE_END.search(text) is None or _ABBREVIATION_END.search(text) is not None


def _stacked(upper: str, lower: str) -> bool:
    """True when two lines are the two halves of one role header (`Employer` over `Title`, or
    the reverse): there is evidence which is which, and `upper` is not a whole header of its
    own that merely wrapped onto `lower`."""
    if not (_reads_as_header_half(upper) and _reads_as_header_half(lower)):
        return False
    if title_comes_first(upper, lower) is None:
        return False
    return _split_pair(upper) is None or (is_title_like(lower) and not is_title_like(upper))


def _halves(upper: str, lower: str) -> tuple[str, str]:
    """The two header lines without the comma or dash a line break left at their edges."""
    return upper.strip(_HALF_EDGE), lower.strip(_HALF_EDGE)


def _date_first_entry(lines: list[_Line], index: int, dates: DateRange) -> _Entry | None:
    """The role whose date line is `index` and whose header is the plain line below it, or the
    two plain lines below it (`Title` then `Employer`)."""
    below = index + 1
    if below >= len(lines) or not _wraps_into_header(lines[below]):
        return None
    text = lines[below].text
    if _BREAK.match(text):
        return _Entry(index, below, index, dates, text, is_break=True)
    second = below + 1
    takes_second = second < len(lines) and _wraps_into_header(lines[second])
    if _split_pair(text) is None and takes_second and _stacked(text, lines[second].text):
        return _Entry(index, second, index, dates, "", pair=_halves(text, lines[second].text))
    return _Entry(index, below, index, dates, text)


def _dated_entry(
    lines: list[_Line], index: int, dates: DateRange, rest: str, consumed: int
) -> _Entry | None:
    """The role whose date line is `index`: its header is the rest of that line or the line
    above, and may take one more line above (the other half, or a header that wrapped)."""
    header = index if rest else index - 1
    if header <= consumed or header < 0:
        return None
    text = rest if rest else lines[header].text
    above = header - 1
    if _BREAK.match(text):
        return _Entry(header, header, index, dates, text, is_break=True)
    if _split_pair(text) is not None or above <= consumed or not _wraps_into_header(lines[above]):
        return _Entry(header, header, index, dates, text)
    upper = lines[above].text
    if _stacked(upper, text):
        return _Entry(above, header, index, dates, "", pair=_halves(upper, text))
    if not rest and _title_employer(f"{upper} {text}"):
        return _Entry(above, header, index, dates, f"{upper} {text}")
    return _Entry(header, header, index, dates, text)


def _entries(lines: list[_Line], warnings: list[str]) -> list[_Entry]:
    entries: list[_Entry] = []
    consumed = -1
    date_first = _starts_with_date_only_line(lines)
    for index, line in enumerate(lines):
        anchor = _is_anchor(line)
        if anchor is None or index <= consumed:
            continue
        dates, rest = anchor
        if date_first and not rest:
            if (entry := _date_first_entry(lines, index, dates)) is None:
                warnings.append("a date range with no role header below it was skipped")
                continue
            entries.append(entry)
            consumed = entry.header
            continue
        if (entry := _dated_entry(lines, index, dates, rest, consumed)) is None:
            warnings.append("a date range with no role header above it was skipped")
            continue
        entries.append(entry)
        consumed = index
    return entries


def _header_ranges(lines: list[_Line], entry: _Entry) -> list[tuple[int, int]]:
    """Character ranges of the header and date lines of a role, one per span."""
    if entry.pair is not None:
        low, high = min(entry.first, entry.date), max(entry.header, entry.date)
        return [(lines[i].start, lines[i].end) for i in range(low, high + 1)]
    ranges = [(lines[entry.header].start, lines[entry.header].end)]
    if entry.first != entry.header and entry.first < entry.date:
        ranges = [(lines[entry.first].start, lines[entry.header].end)]
    if entry.date != entry.header:
        ranges.append((lines[entry.date].start, lines[entry.date].end))
    return ranges


def _ordered(entry: _Entry, default_title_first: bool) -> tuple[str, str] | None:
    """`(title, employer)` of an entry; a contract qualifier is cut from the employer."""
    if entry.pair is None:
        pair = _title_employer(entry.header_text, default_title_first)
    else:
        title_first = title_comes_first(*entry.pair)
        if title_first is None:
            title_first = default_title_first
        pair = entry.pair if title_first else (entry.pair[1], entry.pair[0])
    if pair is None:
        return None
    return pair[0], _QUALIFIER.sub("", pair[1]).strip() or pair[1]


def _role(
    entry: _Entry, pair: tuple[str, str], lines: list[_Line], stop: int, norm: NormalisedText
) -> Role:
    body = lines[max(entry.date, entry.header) + 1 : stop]
    description_spans = _spans(norm, [_strip_bullet(line) for line in body])
    return Role(
        employer=pair[1],
        title=pair[0],
        start=entry.dates.start,
        end=entry.dates.end,
        description=" ".join(s.quote for s in description_spans) or None,
        spans=[*_spans(norm, _header_ranges(lines, entry)), *description_spans],
        provenance="parsed",
    )


def extract_roles(text: str, norm: NormalisedText, section: Section) -> Extraction[Role]:
    """Roles of an experience section, each with spans for its header, dates and description."""
    lines = _lines(text, section)
    warnings: list[str] = []
    entries = _entries(lines, warnings)
    title_first = _document_order([entry.header_text for entry in entries if not entry.is_break])
    roles: list[Role] = []
    for number, entry in enumerate(entries):
        if entry.is_break:
            warnings.append(_BREAK_WARNING)
            continue
        pair = _ordered(entry, title_first)
        if pair is None:
            warnings.append("a role header could not be split into title and employer")
            continue
        stop = entries[number + 1].first if number + 1 < len(entries) else len(lines)
        roles.append(_role(entry, pair, lines, stop, norm))
        if entry.dates.approximate:
            warnings.append("a role has year-only dates; months were assumed")
    return Extraction(roles, warnings)


def _last_part_institution(header: str, institution: str) -> tuple[str, str] | None:
    """`(institution, award)` when `institution` ends in the institution proper and starts with
    award details (`2:1, Marchmont University`): the details go back to the award."""
    *before, last = (part.strip() for part in _PART_BREAK.split(institution))
    if not before or not _INSTITUTION.search(last):
        return None
    if all(_INSTITUTION.search(part) for part in before):
        return None  # `School of Computing, University of Fictionshire` is one institution
    cut = header.rfind(last)
    award = header[:cut].rstrip(_EDGE_PUNCTUATION.replace(")", "").replace("]", ""))
    return (last, award) if cut > 0 and award else None


def _institution_degree(header: str) -> tuple[str | None, str | None] | None:
    parts = _split_pair(header)
    if parts is None:
        parts = (header, "")
    first, second = parts
    if _INSTITUTION.search(first) and not _INSTITUTION.search(second):
        return first, second or None
    if _INSTITUTION.search(second):
        return _last_part_institution(header, second) or (second, first)
    if _DEGREE.search(first) and second and not _GRADE_ONLY.match(second):
        return second, first
    return (first, None) if _INSTITUTION.search(first) else None


_MAX_WRAP_WORDS: Final = 3  # a wrapped institution leaves at most this many words on line two


_UNREADABLE: Final = "an education line could not be understood"


def _education_item(
    line: _Line, norm: NormalisedText, warnings: list[str], *, quiet: bool = False
) -> Education | None:
    pair = _institution_degree(line.text)
    if pair is None or pair[0] is None:
        if not quiet:
            warnings.append(_UNREADABLE)
        return None
    return Education(
        institution=pair[0],
        degree=pair[1],
        spans=_spans(norm, [(line.start, line.end)]),
        provenance="parsed",
    )


def _joins_head(head: _Line | None, line: _Line) -> _Line | None:
    """The degree line `head` and the line after it as one header, when that line names an
    institution (`BEng Software Engineering,` then `Ashgrove College of Technology`)."""
    if head is None or _BULLET.match(line.text) or not _INSTITUTION.search(line.text):
        return None
    return _Line(f"{head.text.rstrip(' ,')}, {line.text}", head.start, line.end)


def _completes_institution(items: list[Education], previous: int, rest: str) -> bool:
    """True when `rest` is the end of an institution name that wrapped (`Marchmont` then
    `University`): the entry so far has no institution word and this line is only one."""
    return (
        _INSTITUTION.search(rest) is not None
        and _DEGREE.search(rest) is None
        and _INSTITUTION.search(items[previous].institution) is None
    )


@dataclass
class _EducationState:
    """What the education reader carries from one line to the next."""

    items: list[Education] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    previous: tuple[int, _Line] | None = None  # (index in items, header line) awaiting a date
    head: _Line | None = None  # a degree line whose institution is on the next line
    date_first: bool = False  # the section puts each date line above its header
    pending: tuple[DateRange, _Line] | None = None  # dates read, header not yet seen
    awaiting_award: bool = False  # the entry just read names an institution and no award yet


def _start_entry(state: _EducationState, line: _Line, rest: str, dates: DateRange | None,
                 norm: NormalisedText) -> None:  # fmt: skip
    """Begin an entry from a header line; a degree-only line waits for its institution."""
    item = _education_item(_Line(rest, line.start, line.end), norm, state.warnings, quiet=True)
    if item is None:
        waits = _DEGREE.search(rest) and not _INSTITUTION.search(rest)
        state.head = _Line(rest, line.start, line.end) if waits else None
        if not waits:
            state.warnings.append(_UNREADABLE)
        return
    state.awaiting_award = item.degree is None
    if dates is None and state.pending is not None:
        pending_dates, pending_line = state.pending
        state.items.append(_with_years(item, pending_dates, norm, pending_line))
        state.pending, state.previous = None, None
        return
    state.items.append(_with_years(item, dates, norm, None) if dates else item)
    state.previous = (len(state.items) - 1, line) if dates is None else None


def _takes_award(state: _EducationState, line: _Line, norm: NormalisedText) -> bool:
    """Give the award on `line` to the institution-only entry on the line above it
    (`University of Fictionshire  2015 - 2018` then `BSc (Hons) Chemistry, 2:2`)."""
    if _BULLET.match(line.text) or _INSTITUTION.search(line.text) or not _DEGREE.search(line.text):
        return False
    item = state.items[-1]
    spans = [*item.spans, *_spans(norm, [(line.start, line.end)])]
    state.items[-1] = item.model_copy(update={"degree": line.text, "spans": spans})
    return True


def extract_education(text: str, norm: NormalisedText, section: Section) -> Extraction[Education]:
    """Education entries: institution, degree and years, each with header and date spans."""
    all_lines = _lines(text, section)
    state = _EducationState(date_first=_starts_with_date_only_line(all_lines))
    for raw in all_lines:
        awaiting, state.awaiting_award = state.awaiting_award, False
        if awaiting and state.items and _takes_award(state, raw, norm):
            continue
        joined = _joins_head(state.head, raw)
        if state.head is not None and joined is None:
            state.warnings.append(_UNREADABLE)
        line, state.head = joined or raw, None
        dates, rest = _split_dated(line)
        if dates is not None and not rest and state.date_first:
            state.pending = (dates, line)
        elif dates is not None and not rest and state.previous is not None:
            index = state.previous[0]
            state.items[index] = _with_years(state.items[index], dates, norm, line)
            state.previous = None
            state.awaiting_award = state.items[index].degree is None
        elif (
            state.previous is not None
            and _is_wrap_tail(line)
            and (
                not (_INSTITUTION.search(rest) or _DEGREE.search(rest))
                or _completes_institution(state.items, state.previous[0], rest)
            )
        ):
            state.previous = _rejoin(state.items, state.previous, line, norm, state.warnings)
        elif _INSTITUTION.search(rest) or _DEGREE.search(rest):
            _start_entry(state, line, rest, dates, norm)
    if state.head is not None:
        state.warnings.append(_UNREADABLE)
    return Extraction(state.items, state.warnings)


def _is_wrap_tail(line: _Line) -> bool:
    """The short second half of a header that wrapped: no bullet, no dates, a few words."""
    return (
        _BULLET.match(line.text) is None
        and find_date_range(line.text, allow_single_year=True) is None
        and len(line.text.split()) <= _MAX_WRAP_WORDS
    )


def _rejoin(
    items: list[Education],
    previous: tuple[int, _Line],
    tail: _Line,
    norm: NormalisedText,
    warnings: list[str],
) -> tuple[int, _Line] | None:
    """Re-read the awaiting header together with the line it wrapped onto."""
    index, head = previous
    joined = _Line(f"{head.text} {tail.text}", head.start, tail.end)
    item = _education_item(joined, norm, warnings)
    if item is None:
        return previous
    items[index] = item
    return index, joined


def _with_years(
    item: Education, dates: DateRange, norm: NormalisedText, line: _Line | None
) -> Education:
    extra = _spans(norm, [(line.start, line.end)]) if line is not None else []
    single = dates.start_year == dates.end_year
    return item.model_copy(
        update={
            "start_year": None if single else dates.start_year,
            "end_year": dates.end_year,
            "spans": [*item.spans, *extra],
        }
    )
