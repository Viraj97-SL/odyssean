"""FR-3, FR-14, C25: rule extractors for roles and education, with spans and no LLM."""

import ast
import inspect
from types import ModuleType

import pytest
from cvgen.layout import Block, blocks, month_label
from hypothesis import given
from hypothesis import strategies as st

import odyssean.cv.dates as dates_module
import odyssean.cv.extractors as extractors_module
import odyssean.cv.parse as parse_module
from odyssean.cv.dates import find_date_range
from odyssean.cv.extractors import extract_education, extract_roles
from odyssean.cv.offsets import NormalisedText, normalise, verify_span
from odyssean.cv.parse import parse_cv_text
from odyssean.cv.sections import split_sections
from odyssean.cv.verify import verify_profile
from odyssean.metrics.personas import PERSONAS, PersonaSpec
from odyssean.profile.models import CandidateProfile, Education, Role, SourceSpan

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


# --- C28: parse orchestrator ------------------------------------------------------------------


def _full_text(persona: PersonaSpec, marker: str) -> str:
    return _text(persona, marker)


@pytest.mark.parametrize("marker", ["", "• ", "- "])
@pytest.mark.parametrize("persona", PERSONAS, ids=lambda p: p.persona_id)
def test_end_to_end_no_llm_matches_ground_truth_fields(persona: PersonaSpec, marker: str) -> None:
    """FR-3, AC-3: one call with no LLM yields a schema-valid profile whose roles, education,
    skills, summary and identity equal the ground truth, with parsed provenance and spans that
    verify, and a ParseReport with counts and the language."""
    text = _full_text(persona, marker)
    profile = parse_cv_text(text, source_file_hash=HASH, parse_method="pdfplumber", page_count=2)

    assert [(r.employer, r.title, r.start, r.end) for r in profile.roles] == [
        (r.employer, r.title, r.start, r.end) for r in persona.roles
    ]
    assert [(e.institution, e.degree) for e in profile.education] == [
        (e.institution, e.degree) for e in persona.education
    ]
    assert {s.skill.label for s in profile.skills} == set(persona.skills)
    assert profile.summary == persona.summary
    assert profile.identity.name == persona.name
    assert profile.identity.email == persona.email
    norm = normalise(text)
    items: list[Role | Education] = [*profile.roles, *profile.education]
    assert all(i.provenance == "parsed" and i.spans for i in items)
    assert all(s.provenance == "parsed" and s.evidence for s in profile.skills)
    assert all(_holds(sp, norm) for i in items for sp in i.spans)
    assert profile.parse_method == "pdfplumber"
    report = profile.parse_report
    assert report.unverified_dropped == 0
    assert report.language in {None, "en"}  # None: too little prose to tell
    assert report.page_count == 2
    assert report.char_count == len(norm.text)
    assert report.fields_extracted == len(profile.roles) + len(profile.education) + len(
        profile.skills
    )
    assert not any("thin" in w for w in report.warnings)


def test_parse_module_imports_no_llm_or_network() -> None:
    """FR-3: the orchestrator works with no LLM; it does not even import one."""
    imported = _imported_modules(parse_module)
    assert not [i for i in imported if "llm" in i or "langchain" in i or "google" in i]


def test_thin_profile_warns_and_non_english_is_flagged() -> None:
    """A CV with almost nothing parseable warns; a German CV carries its language flag."""
    thin = parse_cv_text("Some Person\nJust a line\n", source_file_hash=HASH, parse_method="docx")
    assert thin.parse_report.fields_extracted < 5  # THIN_PROFILE_MIN_FIELDS
    assert any("thin" in w.lower() for w in thin.parse_report.warnings)

    german = (
        "Erfahrung\nDatenwissenschaftler bei Beispiel GmbH | Jan 2020 - Present\n"
        "Wir entwickeln und die Modelle werden mit den Daten für das Team von der Firma "
        "gebaut und in einer Umgebung auf dem Server betrieben, nicht nur für uns.\n"
    )
    parsed = parse_cv_text(german, source_file_hash=HASH, parse_method="docx")
    assert parsed.parse_report.language == "de"
    assert any("language" in w.lower() for w in parsed.parse_report.warnings)


def test_protected_lines_are_dropped_and_counted() -> None:
    """FR-5: a date-of-birth line is blanked, counted and absent from every field."""
    text = "Alex Example\nDate of birth: 01/02/1990\nSkills\nPython\n"
    profile = parse_cv_text(text, source_file_hash=HASH, parse_method="docx")
    assert profile.parse_report.protected_dropped == 1
    assert "1990" not in profile.model_dump_json()


def test_referee_section_is_dropped_and_reported() -> None:
    """FR-5: referee contact details never reach the profile."""
    text = "Alex Example\nSkills\nPython\nReferees\nJo Referee, jo@referee.example\n"
    profile = parse_cv_text(text, source_file_hash=HASH, parse_method="docx")
    assert "referee.example" not in profile.model_dump_json()
    assert profile.parse_report.protected_dropped >= 1
