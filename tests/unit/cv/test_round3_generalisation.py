"""FR-3, FR-5, EXP-009 round 3: UK date forms, heading on the content line, accented names,
header name shapes, `Title (Employer)` and a standalone pronoun line.

Held-out 3 lost most of its score to five general causes. Each test uses a small input and names
no template; the held-out splits are the measurement, these tests are the regression pins.
"""

import pytest

from odyssean.cv.dates import find_date_range
from odyssean.cv.identity import extract_identity
from odyssean.cv.parse import parse_cv_text
from odyssean.cv.protected import drop_protected
from odyssean.cv.sections import split_sections


def _parse(text: str):  # type: ignore[no-untyped-def]
    return parse_cv_text(text, source_file_hash="0" * 64, parse_method="pdfplumber")


# --- 1. dates -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "start", "end"),
    [
        ("01/06/2021 - 28/05/2022", "2021-06", "2022-05"),
        ("01.06.2021 \u2013 28.05.2022", "2021-06", "2022-05"),
        ("1 June 2021 - 28 May 2022", "2021-06", "2022-05"),
        ("01 Jun 2021 to 28th May 2022", "2021-06", "2022-05"),
        ("June 1, 2021 - May 28, 2022", "2021-06", "2022-05"),
        ("June 1st 2021 - May 28th 2022", "2021-06", "2022-05"),
        ("03/06/2020 - 04/07/2021", "2020-06", "2021-07"),  # ambiguous: day first wins
        ("25/12/2019 - 03/01/2021", "2019-12", "2021-01"),  # only day-first is possible
    ],
)
def test_day_first_and_written_dates_are_ranges(line: str, start: str, end: str) -> None:
    """FR-14: `DD/MM/YYYY`, `DD.MM.YYYY`, `DD Month YYYY` and month-first written forms."""
    found = find_date_range(line)
    assert found is not None
    assert (found.start, found.end) == (start, end)
    assert found.approximate is False


def test_day_first_open_range_and_month_year_still_work() -> None:
    """FR-14: no regression on `MM/YYYY` and open ranges."""
    open_range = find_date_range("01/06/2021 - Present")
    assert open_range is not None
    assert (open_range.start, open_range.end) == ("2021-06", None)
    month_year = find_date_range("03/2021 to 01/2023")
    assert month_year is not None
    assert (month_year.start, month_year.end) == ("2021-03", "2023-01")


def test_month_first_numeric_date_is_read_when_day_first_is_impossible() -> None:
    """FR-14: `06/25/2021` cannot be day first, so it is read as month first."""
    found = find_date_range("06/25/2021 - 07/30/2022")
    assert found is not None
    assert (found.start, found.end) == ("2021-06", "2022-07")


def test_impossible_date_is_not_a_range() -> None:
    assert find_date_range("31/31/2021 - 05/06/2022") is None


# --- 2. heading on the content line ---------------------------------------------------------


def test_heading_fused_with_its_first_line_is_found() -> None:
    """FR-3: `Work experience 01/06/2021 - Present` opens the experience section."""
    text = (
        "Ada Example\nada@example.net\n"
        "Profile Statistician turned data scientist, five years of experiments in industry.\n"
        "Work experience 01/06/2021 - Present\nData Scientist at Northwind Ltd\n- Built models.\n"
        "Education and training 2014 - 2016\nMSc Statistics at Penrose University\n"
        "Skills Python, SQL\n"
    )
    result = split_sections(text)
    assert [s.kind for s in result.sections] == ["summary", "experience", "education", "skills"]
    first = result.sections[1]
    assert text[first.start : first.end].startswith("01/06/2021 - Present")


def test_fused_heading_yields_roles_and_education() -> None:
    profile = _parse(
        "Ada Example\nada@example.net\n"
        "Work experience 01/06/2021 - Present\nData Scientist at Northwind Ltd\n- Built models.\n"
        "Education and training 2014 - 2016\nMSc Statistics at Penrose University\n"
        "Skills Python, SQL\n"
    )
    assert [(r.title, r.employer) for r in profile.roles] == [("Data Scientist", "Northwind Ltd")]
    assert [e.institution for e in profile.education] == ["Penrose University"]
    assert {s.skill.label for s in profile.skills} >= {"Python", "SQL"}


@pytest.mark.parametrize(
    "line",
    [
        "Education Officer, Northwind Council 01/2019 - 02/2021",
        "Experience in building production pipelines for retail clients.",
        "Skills development lead for graduate programmes.",
        "About Northwind, a retailer of imaginary goods.",
    ],
)
def test_sentence_starting_with_a_heading_word_is_not_a_heading(line: str) -> None:
    """FR-3: a job title or sentence that merely starts with a heading word stays body text."""
    text = f"Ada Example\nada@example.net\nExperience\n{line}\n- Did work.\n"
    result = split_sections(text)
    assert [s.kind for s in result.sections] == ["experience"]
    assert line in text[result.sections[0].start : result.sections[0].end]


# --- 3. unicode names -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["Zoë Okonkwo-Reyes", "José Álvarez", "Siobhán O'Neill", "Łukasz Wiśniewski", "Aoife McDonald",
     "Jan van der Berg", "Nguyễn Thị Hạnh", "ŁUKASZ WIŚNIEWSKI", "Mary-Jane Smith-Ōta"],
)  # fmt: skip
def test_unicode_names_are_read(name: str) -> None:
    """FR-5: accented, hyphenated, apostrophed and capitalised non-ASCII names are names."""
    text = f"{name}\nada@example.net | 07700 900123\nExperience\nEngineer, Northwind Ltd\n"
    assert extract_identity(text, split_sections(text).preamble).name == name


@pytest.mark.parametrize("line", ["Data Scientist", "Curriculum Vitae", "Södertälje"])
def test_non_name_lines_stay_non_names(line: str) -> None:
    text = f"{line}\nada@example.net\nExperience\nEngineer, Northwind Ltd\n"
    assert extract_identity(text, split_sections(text).preamble).name is None


# --- 4. header name shapes ------------------------------------------------------------------


def _name_of(header: str) -> str | None:
    text = f"{header}\nada@example.net | 07700 900123\nExperience\nEngineer, Northwind Ltd\n"
    return extract_identity(text, split_sections(text).preamble).name


def test_surname_comma_forename() -> None:
    """FR-5: `Surname, Forename` is read as `Forename Surname`."""
    assert _name_of("Example, Ada") == "Ada Example"
    assert _name_of("Okonkwo-Reyes, Zoë") == "Zoë Okonkwo-Reyes"


def test_name_then_job_title_after_a_bar() -> None:
    """FR-5: `Name | Job title` gives the name."""
    assert _name_of("Ada Example | Senior Data Scientist") == "Ada Example"


def test_three_word_name_over_two_lines() -> None:
    """FR-5: a two-word first line plus a single surname line is one three-word name."""
    assert _name_of("Rhys Penhallow\nAshdown (he/him)") == "Rhys Penhallow Ashdown"


def test_place_line_is_not_joined_to_the_name() -> None:
    assert _name_of("Ada Example\nLondon") == "Ada Example"


def test_comma_line_that_is_a_place_is_not_a_name() -> None:
    assert _name_of("Leeds, UK") is None


# --- 4b. standalone pronoun line -----------------------------------------------------------


@pytest.mark.parametrize("pronouns", ["she/her", "They/Them", "he / him", "she/her/hers"])
def test_standalone_pronoun_line_is_dropped(pronouns: str) -> None:
    """FR-5, T-37: a pronoun-only line is a protected attribute and is blanked."""
    text = f"Ada Example\n{pronouns}\nada@example.net\nExperience\n"
    dropped = drop_protected(text)
    assert pronouns not in dropped.text
    assert dropped.counts.get("gender") == 1
    assert len(dropped.text) == len(text)


def test_prose_with_a_slash_is_not_a_pronoun_line() -> None:
    text = "Ada Example\nclient/server\nand/or\nExperience\n"
    assert drop_protected(text).counts == {}


# --- 5. Title (Employer) ---------------------------------------------------------------------


def test_title_with_employer_in_brackets() -> None:
    """FR-3: `Title (Employer)` is a role header."""
    profile = _parse(
        "Ada Example\nada@example.net\nExperience\n"
        "Senior Data Scientist (Cathcart and Wynn LLP) 01/06/2021 - Present\n- Built models.\n"
        "Education\nMSc Statistics (St Aldric's University) 2014 - 2016\nSkills\nPython\n"
    )
    assert [(r.title, r.employer) for r in profile.roles] == [
        ("Senior Data Scientist", "Cathcart and Wynn LLP")
    ]
    assert [(e.institution, e.degree) for e in profile.education] == [
        ("St Aldric's University", "MSc Statistics")
    ]


def test_bracketed_qualifier_is_not_an_employer() -> None:
    """FR-3: `(contract)` after a title with a proper separator is left alone."""
    profile = _parse(
        "Ada Example\nada@example.net\nExperience\n"
        "Data Engineer (contract), Northwind Ltd 01/2021 - 06/2022\n- Built models.\n"
    )
    assert profile.roles[0].employer == "Northwind Ltd"
