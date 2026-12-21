"""FR-2, FR-3: side-by-side text columns, rule lines and skills-table cells (no layout named)."""

import string

import pytest
from hypothesis import given
from hypothesis import strategies as st

from odyssean.cv.cleanup import blank_noise, is_noise_line
from odyssean.cv.columns import unfold_columns
from odyssean.cv.skill_cells import skill_text, split_cells

_TWO_COLUMNS = "\n".join(
    [
        "Pat Example",
        "SKILLS              PROFILE",
        "Python              Analyst with five years",
        "SQL                 of reporting experience.",
        "                    EXPERIENCE",
        "INTERESTS           Data Analyst, Northwind Traders Ltd",
        "Chess               Jan 2020 - Mar 2022",
    ]
)


def test_right_column_is_read_after_the_left_one() -> None:
    """FR-2: the left column comes first, the right column after it, each in its own order."""
    assert unfold_columns(_TWO_COLUMNS).split("\n") == [
        "Pat Example",
        "SKILLS",
        "Python",
        "SQL",
        "INTERESTS",
        "Chess",
        "PROFILE",
        "Analyst with five years",
        "of reporting experience.",
        "EXPERIENCE",
        "Data Analyst, Northwind Traders Ltd",
        "Jan 2020 - Mar 2022",
    ]


def test_a_line_that_crosses_the_gutter_stays_between_the_bands() -> None:
    """FR-2: a full-width banner line keeps its place; the columns above and below unfold."""
    banner = "A full-width line that runs across both of the columns"
    lines = _TWO_COLUMNS.split("\n")
    unfolded = unfold_columns("\n".join([*lines[:4], banner, *lines[4:]])).split("\n")
    assert unfolded.index("SQL") < unfolded.index("PROFILE") < unfolded.index(banner)
    assert unfolded.index(banner) < unfolded.index("INTERESTS") < unfolded.index("EXPERIENCE")


@pytest.mark.parametrize(
    "text",
    [
        # a date column beside the entries: one flow, not two columns
        "Pat Example\nEXPERIENCE\n2020 - 2022    Data Analyst, Northwind Traders Ltd\n"
        "2018 - 2020    Junior Analyst, Fictional Bank plc\n2016 - 2018    Intern, Acme Ltd\n"
        "2014 - 2016    Clerk, Acme Ltd\n2012 - 2014    Clerk, Other Ltd\n",
        # a skills table: rows must stay rows
        "Pat Example\nSKILLS\nSkill       Level\nPython      Advanced\nSQL         Expert\n"
        "Spark       Basic\nKafka       Basic\ndbt         Basic\n",
        # right-aligned dates
        "Pat Example\nEXPERIENCE\nData Analyst, Northwind Traders Ltd      Jan 2020 - Mar 2022\n"
        "Junior Analyst, Fictional Bank plc       Jan 2018 - Dec 2019\n",
        # tab-separated text carries no column positions
        "SKILLS\tPROFILE\nPython\tAnalyst\nSQL\tAnalyst\nR\tAnalyst\nGo\tAnalyst\nC\tAnalyst\n",
        "",
    ],
)
def test_text_without_two_headed_columns_is_unchanged(text: str) -> None:
    """FR-2: nothing is unfolded unless each column holds a section heading of its own."""
    assert unfold_columns(text) == text


@given(st.lists(st.text(alphabet=string.ascii_letters + " ,.-:", max_size=40), max_size=30))
def test_unfolding_keeps_every_word_and_never_raises(lines: list[str]) -> None:
    """FR-2 property: unfolding only moves text; no word is added or lost."""
    text = "\n".join(lines)
    assert sorted(unfold_columns(text).split()) == sorted(text.split())


@pytest.mark.parametrize(
    "line", ["--------", "========", "________", "  ----------  ", "* * *".replace(" ", ""), "..."]
)
def test_rule_lines_are_blanked_in_place(line: str) -> None:
    """FR-3: a rule under a heading becomes spaces, so every other offset is unchanged."""
    text = f"Skills\n{line}\nPython"
    blanked = blank_noise(text)
    assert len(blanked) == len(text)
    assert blanked.split("\n") == ["Skills", " " * len(line), "Python"]


@pytest.mark.parametrize(
    "line",
    ["Full UK driving licence", "Driving licence: full, clean", "Full, clean driving license"],
)
def test_driving_licence_lines_are_noise(line: str) -> None:
    """FR-3: a driving-licence line is no skill."""
    assert is_noise_line(line)


@pytest.mark.parametrize("line", ["- Python", "C++", "Drove adoption of dbt", "A-Levels", "--"])
def test_content_lines_are_not_noise(line: str) -> None:
    """FR-3: bullets, short tokens and prose are kept."""
    assert not is_noise_line(line)
    assert blank_noise(line) == line


@pytest.mark.parametrize(
    ("cell", "skill"),
    [
        ("Python", "Python"),
        ("Python (Advanced)", "Python"),
        ("SQL - 8 years", "SQL"),
        ("Apache Spark: 3/5", "Apache Spark"),
        ("Tableau 2 yrs", "Tableau"),
        ("Visual Basic", "Visual Basic"),
        ("Advanced Excel", "Advanced Excel"),
        ("Angular 2", "Angular 2"),
        ("Python 3", "Python 3"),
        ("Advanced", ""),
        ("6", ""),
        ("3+ years", ""),
        ("Level", ""),
        ("Working knowledge", ""),
    ],
)
def test_skill_of_a_cell(cell: str, skill: str) -> None:
    """FR-13: a rating after the skill is cut off; a level, number or header is no skill."""
    assert skill_text(cell) == skill


@given(st.text(alphabet=string.ascii_letters + string.digits + " ,;|\t()-:/+", max_size=80))
def test_cells_are_verbatim_slices_of_the_line(line: str) -> None:
    """FR-4 property: every skill cell is the text of the line at the offset reported."""
    for label, offset in split_cells(line):
        assert label
        assert line[offset : offset + len(label)] == label
