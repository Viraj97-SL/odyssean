"""FR-3, FR-14, C25: rule extractors for roles and education, with spans and no LLM."""

import ast
import inspect
from types import ModuleType

import pytest
from cvgen.layout import Block, blocks, month_label
from hypothesis import given
from hypothesis import strategies as st

import atalanta.cv.dates as dates_module
import atalanta.cv.extractors as extractors_module
from atalanta.cv.dates import find_date_range
from atalanta.cv.extractors import extract_education, extract_roles
from atalanta.cv.offsets import NormalisedText, normalise, verify_span
from atalanta.cv.sections import split_sections
from atalanta.cv.verify import verify_profile
from atalanta.metrics.personas import PERSONAS, PersonaSpec
from atalanta.profile.models import CandidateProfile, SourceSpan

HASH = "0" * 64


def _text(persona: PersonaSpec, bullet_marker: str) -> str:
    lines = [
        bullet_marker + b.text if b.style == "bullet" else b.text
        for b in blocks(persona)
        if isinstance(b, Block)
    ]
    return "\n".join(lines)


def _holds(span: SourceSpan, norm: NormalisedText) -> bool:
    return verify_span(norm, span.start, span.end, span.quote)


@pytest.mark.parametrize("marker", ["", "• ", "- "])
@pytest.mark.parametrize("persona", PERSONAS, ids=lambda p: p.persona_id)
def test_profile_spans_and_no_llm(persona: PersonaSpec, marker: str) -> None:
    """AC-3: roles and education match the ground truth, every value carries verifiable spans and
    `parsed` provenance, and nothing is dropped by the span verifier."""
    text = _text(persona, marker)
    norm = normalise(text)
    split = split_sections(text)
    sections = {s.kind: s for s in split.sections}
    roles = extract_roles(text, norm, sections["experience"])
    education = extract_education(text, norm, sections["education"])

    assert [(r.employer, r.title, r.start, r.end) for r in roles.items] == [
        (
            r.employer,
            r.title,
            r.start,
            r.end,
        )
        for r in persona.roles
    ]
    for parsed, truth in zip(roles.items, persona.roles, strict=True):
        assert parsed.provenance == "parsed"
        assert parsed.description == " ".join(truth.bullets)
        assert parsed.spans
        assert all(_holds(s, norm) for s in parsed.spans)
    assert [(e.institution, e.degree, e.start_year, e.end_year) for e in education.items] == [
        (e.institution, e.degree, e.start_year, e.end_year) for e in persona.education
    ]
    assert all(e.spans and all(_holds(s, norm) for s in e.spans) for e in education.items)

    profile = CandidateProfile(
        profile_id="p",
        parse_method="rules",
        source_file_hash=HASH,
        roles=roles.items,
        education=education.items,
    )
    assert verify_profile(profile, norm).parse_report.unverified_dropped == 0


def _imported_modules(module: ModuleType) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(inspect.getsource(module))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
    return found


def test_extractors_import_no_llm_or_network() -> None:
    """FR-3: extraction works with no LLM; the modules do not even import one."""
    for module in (dates_module, extractors_module):
        imported = _imported_modules(module)
        assert not [i for i in imported if "llm" in i or "langchain" in i or "google" in i]


def test_awkward_layouts_are_understood_or_skipped() -> None:
    """Header and date on one line, 'Title at Employer', swapped order, and a bullet that
    mentions a year range is not a new role."""
    text = (
        "Experience\n"
        "Data Scientist at Acme Ltd | Mar 2021 - Present\n"
        "Built forecasting models (2019-2020 pilot) used across the business.\n"
        "Globex Limited, Research Engineer\n"
        "01/2018 - 02/2021\n"
        "Wrote papers.\n"
        "Mystery line with no structure\n"
    )
    norm = normalise(text)
    section = split_sections(text).sections[0]
    result = extract_roles(text, norm, section)
    assert [(r.title, r.employer, r.start, r.end) for r in result.items] == [
        ("Data Scientist", "Acme Ltd", "2021-03", None),
        ("Research Engineer", "Globex Limited", "2018-01", "2021-02"),
    ]
    assert result.items[0].description is not None
    assert "2019-2020 pilot" in result.items[0].description


def test_year_only_dates_are_flagged_approximate() -> None:
    found = find_date_range("2019 - 2021")
    assert found is not None
    assert (found.start, found.end, found.approximate) == ("2019-01", "2021-12", True)


@pytest.mark.parametrize(
    ("line", "start", "end"),
    [
        ("Mar 2021 - Present", "2021-03", None),
        ("March 2021 – Jan 2023", "2021-03", "2023-01"),
        ("Sept 2018 to current", "2018-09", None),
        ("03/2021 - 01/2023", "2021-03", "2023-01"),
        ("2021-03 to 2023-01", "2021-03", "2023-01"),
        ("Jan 2020 — now", "2020-01", None),
    ],
)
def test_date_range_formats(line: str, start: str, end: str | None) -> None:
    found = find_date_range(line)
    assert found is not None
    assert (found.start, found.end) == (start, end)
    assert not found.approximate


def test_backwards_range_is_not_a_range() -> None:
    assert find_date_range("Mar 2023 - Jan 2021") is None


_MONTHS = st.tuples(st.integers(1990, 2035), st.integers(1, 12))


def _label(point: tuple[int, int], style: int) -> str:
    year, month = point
    iso = f"{year}-{month:02d}"
    return [month_label(iso), f"{month:02d}/{year}", iso, month_label(iso).upper()][style]


@given(
    start=_MONTHS,
    length=st.integers(0, 240),
    style=st.integers(0, 3),
    separator=st.sampled_from([" - ", " – ", " — ", " to ", "-"]),
    open_ended=st.booleans(),
)
def test_date_range_round_trip(
    start: tuple[int, int], length: int, style: int, separator: str, open_ended: bool
) -> None:
    """Any formatted month range parses back to the same months; open-ended ranges stay open."""
    index = start[0] * 12 + start[1] - 1 + length
    end = (index // 12, index % 12 + 1)
    if style == 2 and separator == "-":
        separator = " - "  # an ISO month followed by a bare hyphen is ambiguous by design
    right = "Present" if open_ended else _label(end, style)
    found = find_date_range(f"{_label(start, style)}{separator}{right}")
    assert found is not None
    assert found.start == f"{start[0]}-{start[1]:02d}"
    assert found.end == (None if open_ended else f"{end[0]}-{end[1]:02d}")


@given(st.text(max_size=80))
def test_date_parser_never_raises_and_never_returns_backwards(line: str) -> None:
    found = find_date_range(line)
    if found is not None and found.end is not None:
        assert found.start <= found.end
