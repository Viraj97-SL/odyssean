"""FR-2, FR-3, FR-5, EXP-009 held-out evaluation: general causes found on unseen layouts.

The held-out split (`docs/evals/heldout1`) showed what the EXP-009 fixes did not cover: three
columns, a job title above the name, a name in capitals, `2019/03` dates, contact details away
from the header, and education headers that wrap inside a narrow column. Each test pins one
general rule with small inputs; none of them names a held-out template.
"""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from odyssean.cv.dates import find_date_range
from odyssean.cv.extract_pdf import Word, extract_pdf_file, find_columns
from odyssean.cv.identity import extract_identity
from odyssean.cv.parse import parse_cv_text
from odyssean.cv.sections import split_sections
from odyssean.profile.models import CandidateProfile

HELDOUT = Path(__file__).resolve().parents[3] / "docs" / "evals" / "heldout1" / "cv_parse" / "cvs"


def _parse_text(text: str) -> CandidateProfile:
    return parse_cv_text(text, source_file_hash="0" * 64, parse_method="pdfplumber")


def _identity(text: str) -> Any:
    return extract_identity(text, split_sections(text).preamble)


@pytest.mark.parametrize(
    ("line", "start", "end"),
    [
        ("2019/03 - 2022/04", "2019-03", "2022-04"),
        ("Engineer 2019/03 \u2013 Present", "2019-03", None),
        ("2019.03 - 2021.11", "2019-03", "2021-11"),
        ("03.2019 \u2013 01.2021", "2019-03", "2021-01"),
        ("Jan 2021 \u2013 Present", "2021-01", None),
    ],
)
def test_year_first_and_dotted_months_are_dates(line: str, start: str, end: str | None) -> None:
    """FR-3: `2019/03` and `2019.03` read like `2019-03`; the other formats still work."""
    found = find_date_range(line)
    assert found is not None
    assert (found.start, found.end) == (start, end)


@pytest.mark.parametrize("line", ["Version 2019/03/15 released", "Scored 2020.5 on the test"])
def test_ordinary_numbers_are_not_date_ranges(line: str) -> None:
    """FR-3: a lone year-month or a decimal is not a range."""
    assert find_date_range(line) is None


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Machine Learning Engineer\nAda Example\nada@example.net\nSummary\nx\n", "Ada Example"),
        ("Senior Data Scientist\nADA EXAMPLE\nada@example.net\nSummary\nx\n", "ADA EXAMPLE"),
        ("ADA EXAMPLE\nada@example.net\nSummary\nx\n", "ADA EXAMPLE"),
        ("Dr Ada Example, MSc\nada@example.net\nSummary\nx\n", "Ada Example"),
        ("Ms. Ada Example PhD\nada@example.net\nSummary\nx\n", "Ada Example"),
        ("Mary-Anne O'Brien\nm@example.net\nSummary\nx\n", "Mary-Anne O'Brien"),
    ],
)
def test_name_skips_job_titles_and_reads_capitals_and_honorifics(text: str, name: str) -> None:
    """FR-5: a job title is not a name; capitals, honorifics and credentials are tolerated."""
    assert _identity(text).name == name


@pytest.mark.parametrize(
    "first_line", ["Curriculum Vitae", "CURRICULUM VITAE", "Resume", "Lead Data Engineer"]
)
def test_document_titles_and_job_titles_are_not_names(first_line: str) -> None:
    """FR-5: `Curriculum Vitae` and titles at the top are skipped, never returned as a name."""
    assert _identity(f"{first_line}\nada@example.net\nSummary\nx\n").name is None


FOOTER_CV = """Ada Example
Machine Learning Engineer
Summary
Builds models.
Experience
Machine Learning Engineer, Northwind Labs
Jan 2021 - Present
- Shipped a ranking service.
Education
BSc Mathematics, University of Fictionshire
2013 - 2017
Skills
Python, SQL
ada.example@example.net | 07700 900123
10 Specimen Lane, Leeds ZZ9 9ZZ
https://www.linkedin.com/in/synthetic-ada-example
"""


def test_contact_details_in_the_footer_fill_identity_and_leave_skills_alone() -> None:
    """FR-5: contact-only lines after the last heading are identity, not skills."""
    profile = _parse_text(FOOTER_CV)
    assert profile.identity.email == "ada.example@example.net"
    assert profile.identity.phone == "07700 900123"
    assert profile.identity.postcode == "ZZ9 9ZZ"
    assert profile.identity.linkedin == "https://www.linkedin.com/in/synthetic-ada-example"
    assert profile.identity.name == "Ada Example"
    labels = {s.skill.label.casefold() for s in profile.skills}
    assert labels == {"python", "sql"}


def test_a_referee_block_never_supplies_the_candidates_contact_details() -> None:
    """FR-5: with no contact details of the candidate, referee lines are still not used."""
    text = (
        FOOTER_CV.split("ada.example@example.net")[0] + "References\nJo Referee, jo@example.net\n"
    )
    assert _parse_text(text).identity.email is None


def test_header_contact_details_win_over_later_ones() -> None:
    """FR-5: a stray line never overrides what the header says."""
    text = "Ada Example\nada@example.net\nSummary\nx\nSkills\nPython\nother@example.org\n"
    assert _parse_text(text).identity.email == "ada@example.net"


def _education(text: str) -> list[tuple[str, str | None, int | None, int | None]]:
    profile = _parse_text(f"Ada Example\nada@example.net\nEducation\n{text}\nSkills\nPython\n")
    return [(e.institution, e.degree, e.start_year, e.end_year) for e in profile.education]


def test_institution_that_wrapped_onto_a_second_line_is_rejoined() -> None:
    """FR-3: `BSc Mathematics, Marchmont` + `University` is one entry, not two."""
    got = _education("BSc Mathematics, Marchmont\nUniversity\n2013 - 2017")
    assert got == [("Marchmont University", "BSc Mathematics", 2013, 2017)]


def test_header_wrapped_after_the_comma_is_rejoined() -> None:
    """FR-3: a degree line that ends in a comma takes its institution from the next line."""
    got = _education("BEng Software Engineering,\nAshgrove College of Technology\n2011 - 2015")
    assert got == [("Ashgrove College of Technology", "BEng Software Engineering", 2011, 2015)]


def test_two_separate_education_entries_are_not_merged() -> None:
    """FR-3: the new wrap rules keep entries that really are separate."""
    got = _education(
        "MSc Statistics, Fabled Institute of Technology\n2017 - 2019\n"
        "BSc Physics, University of Fictionshire\n2013 - 2017"
    )
    assert [g[0] for g in got] == ["Fabled Institute of Technology", "University of Fictionshire"]


def _boxes(*columns: tuple[float, float, int]) -> list[Word]:
    return [Word(a, b) for a, b, count in columns for _ in range(count)]


def test_three_columns_give_two_splits_in_reading_order() -> None:
    """FR-2: every gutter of a three-column page is found, not just the widest."""
    found = find_columns(_boxes((36, 180, 30), (200, 360, 60), (380, 540, 40)))
    assert found is not None
    kind, splits = found
    assert kind == "two_column"
    assert len(splits) == 2
    assert 180 <= splits[0] <= 200
    assert 360 <= splits[1] <= 380


def test_a_right_aligned_date_column_is_not_a_column() -> None:
    """FR-2: a handful of dates at the right edge do not split a single-column page."""
    words = _boxes((36, 400, 200), (480, 540, 12))
    assert find_columns(words) is None


def test_two_columns_keep_the_old_rule() -> None:
    """FR-2: the two-column and sidebar answers of EXP-009 are unchanged."""
    assert find_columns(_boxes((50, 280, 50), (320, 550, 50))) == ("two_column", [320.0])
    found = find_columns(_boxes((20, 170, 20), (200, 560, 80)))
    assert found is not None
    assert found[0] == "sidebar"
    assert find_columns(_boxes((50, 500, 100))) is None


def _truth(pdf: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(pdf.with_suffix(".truth.json").read_text(encoding="utf-8"))
    return loaded


@pytest.mark.parametrize("pdf", sorted(HELDOUT.glob("*.three_column.pdf")), ids=lambda p: p.stem)
def test_three_column_pdf_reads_each_column_in_turn(pdf: Path) -> None:
    """FR-2: role headers survive a three-column page and the roles parse."""
    text = extract_pdf_file(pdf).text
    flat = " ".join(text.split())
    for role in _truth(pdf)["roles"]:
        assert f"{role['title']}, {role['employer']}" in flat
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    profile = parse_cv_text(text, source_file_hash=digest, parse_method="pdfplumber")
    assert {r.employer for r in profile.roles} == {r["employer"] for r in _truth(pdf)["roles"]}
    assert profile.identity.name == _truth(pdf)["identity"]["name"]


def test_phone_and_url_that_wrapped_off_a_stray_contact_line_are_joined() -> None:
    """FR-5: in a narrow sidebar read after the body, `020` / `7946 0587` and a URL that broke
    inside a word are still one phone number and one URL, and leave no stray text behind."""
    text = (
        "Ada Example\nSummary\nBuilds models.\nExperience\nEngineer, Northwind Labs\n"
        "Jan 2021 - Present\n- Shipped it.\n"
        "ada.example@example.net | 020\n7946 0587\n"
        "https://www.linkedin.com/in/synthetic-ad\na-example\n"
        "Skills\nPython\n"
    )
    profile = _parse_text(text)
    assert profile.identity.phone == "020 7946 0587"
    assert profile.identity.linkedin == "https://www.linkedin.com/in/synthetic-ada-example"
    role = profile.roles[0]
    assert "a-example" not in (role.description or "")
    assert "7946" not in (role.description or "")


def test_a_lowercase_word_after_a_header_url_is_only_joined_when_it_continues_it() -> None:
    """FR-5: a capitalised line after the URL (a city, a heading) is never glued on."""
    text = "Ada Example\nhttps://www.linkedin.com/in/synthetic-ada\nLeeds\nSummary\nx\n"
    assert _identity(text).linkedin == "https://www.linkedin.com/in/synthetic-ada"
