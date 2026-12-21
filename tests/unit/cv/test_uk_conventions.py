"""FR-3, FR-5, FR-14: UK CV conventions, one small input per rule (no layout is named).

Heading synonyms and decoration, date forms, UK qualifications, postcodes and phone numbers,
`Curriculum Vitae` title lines, and personal lines (date of birth, nationality, right to work)
that must never become a skill or a role. All names, numbers and addresses are invented: Ofcom
drama phone ranges, `example.test` emails and the non-existent `ZZ` / `Z` postcode areas.
"""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from odyssean.cv.contact import PHONE, POSTCODE
from odyssean.cv.dates import find_date_range
from odyssean.cv.parse import parse_cv_text
from odyssean.cv.protected import drop_protected
from odyssean.cv.sections import split_sections
from odyssean.profile.models import CandidateProfile


def _parse(text: str) -> CandidateProfile:
    return parse_cv_text(text, source_file_hash="0" * 64, parse_method="text")


# --- headings -------------------------------------------------------------------------------

_SYNONYMS = [
    ("Personal Statement", "summary"),
    ("Personal Profile", "summary"),
    ("Profile", "summary"),
    ("Career Summary", "summary"),
    ("Professional Summary", "summary"),
    ("Key Skills", "skills"),
    ("Core Competencies", "skills"),
    ("Areas of Expertise", "skills"),
    ("IT Skills", "skills"),
    ("Employment History", "experience"),
    ("Career History", "experience"),
    ("Work Experience", "experience"),
    ("Professional Experience", "experience"),
    ("Academic Appointments", "experience"),
    ("Education and Qualifications", "education"),
    ("Education & Qualifications", "education"),
    ("Qualifications", "education"),
    ("Academic and Professional Qualifications", "education"),
]
_DECORATIONS = ["{}", "{}:", "{} :", "--- {} ---", "== {} ==", "{}\n==========", "{}\n__________"]


@pytest.mark.parametrize(("heading", "kind"), _SYNONYMS)
@pytest.mark.parametrize("case", [str, str.upper, str.lower])
def test_uk_heading_synonyms_in_any_case(heading: str, kind: str, case: type[str]) -> None:
    """FR-3: UK heading synonyms in Title Case, ALL CAPS and lower case."""
    result = split_sections(f"Pat Example\n{case(heading)}\nbody text here")
    assert [section.kind for section in result.sections] == [kind]


@pytest.mark.parametrize("decoration", _DECORATIONS)
def test_heading_with_colon_rule_or_underline(decoration: str) -> None:
    """FR-3: a trailing colon, a rule around the heading and an underline below it."""
    heading = decoration.format("EMPLOYMENT HISTORY")
    profile = _parse(
        f"Pat Example\n{heading}\nData Analyst, Northwind Traders Ltd\nJan 2020 - Mar 2022\n"
        "- Built reports.\nKey Skills\n----------\nPython, SQL"
    )
    assert [(r.title, r.employer) for r in profile.roles] == [
        ("Data Analyst", "Northwind Traders Ltd")
    ]
    assert [s.skill.label for s in profile.skills] == ["Python", "SQL"]


@pytest.mark.parametrize(
    "heading",
    [
        "Training",
        "Training and Development",
        "Professional Development",
        "Professional Memberships",
        "Voluntary Work",
        "Volunteering",
        "Interests",
        "Hobbies",
        "Hobbies and Interests",
        "Publications",
        "Grants and Funding",
        "Teaching",
        "Additional Information",
        "INTERESTS:",
    ],
)
def test_other_headings_end_the_section_before_them(heading: str) -> None:
    """FR-3: a heading of a section the profile has no field for still ends the skills list."""
    profile = _parse(f"Pat Example\nSkills\nPython, SQL\n{heading}\nChess, Hillwalking 2019 - 2021")
    assert [s.skill.label for s in profile.skills] == ["Python", "SQL"]
    assert profile.roles == []


def test_interests_on_the_heading_line_are_not_skills() -> None:
    """FR-3: `Interests: chess` on one line is an interests section, not a skill."""
    profile = _parse("Pat Example\nSkills\nPython\nInterests: chess, baking\nHobbies: running")
    assert [s.skill.label for s in profile.skills] == ["Python"]


@pytest.mark.parametrize(
    "line",
    [
        "References available on request",
        "References available upon request.",
        "REFERENCES ARE AVAILABLE ON REQUEST",
        "References will be supplied on request",
        "Referees available on request",
        "References: available on request",
    ],
)
def test_references_statement_is_dropped_not_parsed(line: str) -> None:
    """FR-5: the `References available on request` line is a referee section, never a skill."""
    profile = _parse(f"Pat Example\nSkills\nPython\n{line}")
    assert [s.skill.label for s in profile.skills] == ["Python"]
    assert split_sections(f"Pat Example\nSkills\nPython\n{line}").dropped == ("referees",)


def test_sub_labels_inside_a_role_do_not_end_the_experience_section() -> None:
    """FR-3: `Key achievements:` or `Training:` inside a role is not a section heading."""
    profile = _parse(
        "Pat Example\nCareer History\nData Analyst, Northwind Traders Ltd\nJan 2020 - Mar 2022\n"
        "Key achievements:\n- Cut costs.\nTraining: led the graduate scheme\n"
        "Teaching Fellow in Statistics, University of Fictionshire\nJan 2018 - Dec 2019\n"
    )
    assert [r.employer for r in profile.roles] == [
        "Northwind Traders Ltd",
        "University of Fictionshire",
    ]


def test_sections_of_the_same_kind_are_all_read() -> None:
    """FR-3: `Education` and a separate `Qualifications`, or two skills blocks, are merged."""
    profile = _parse(
        "Pat Example\nEducation\nBSc (Hons) Physics, University of Fictionshire, 2010 - 2013\n"
        "Key Skills\nPython\nQualifications\nPGCE, Marchmont University, 2014\nIT Skills\nSQL"
    )
    assert [e.institution for e in profile.education] == [
        "University of Fictionshire",
        "Marchmont University",
    ]
    assert [s.skill.label for s in profile.skills] == ["Python", "SQL"]


def test_career_summary_that_lists_dated_roles_is_the_experience_section() -> None:
    """FR-3: `Career Summary` is a profile unless it holds dated roles."""
    profile = _parse(
        "Pat Example\nCareer Summary\nData Analyst, Northwind Traders Ltd\nJan 2020 - Mar 2022\n"
        "Junior Analyst, Fictional Bank plc\nJan 2018 - Dec 2019\n"
    )
    assert [r.employer for r in profile.roles] == ["Northwind Traders Ltd", "Fictional Bank plc"]
    assert profile.summary is None


# --- dates ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "start", "end"),
    [
        ("Sept 2021 \u2013 Present", "2021-09", None),
        ("Sept. 2021 \u2014 present", "2021-09", None),
        ("Sep '21 - Mar '23", "2021-09", "2023-03"),
        ("Sep \u201921 \u2013 Mar \u201923", "2021-09", "2023-03"),
        ("2016 \u2013 Sep '21", "2016-01", "2021-09"),
        ("09/2021 - 03/2023", "2021-09", "2023-03"),
        ("2019-2021", "2019-01", "2021-12"),
        ("2019\u20132021", "2019-01", "2021-12"),
        ("April 2021 to date", "2021-04", None),
        ("2020 \u2013 to date", "2020-01", None),
        ("Jan 2024 \u2013 ongoing", "2024-01", None),
        ("June 2012 until August 2015", "2012-06", "2015-08"),
        ("September 2015 to March 2021", "2015-09", "2021-03"),
        ("Mar \u2013 Sep 2022", "2022-03", "2022-09"),
        ("March to September 2022", "2022-03", "2022-09"),
        ("Autumn 2019 \u2013 Summer 2021", "2019-09", "2021-08"),
        ("Spring 2020 - present", "2020-03", None),
        ("Winter 2019 - Spring 2020", "2019-12", "2020-05"),
    ],
)
def test_uk_date_forms(line: str, start: str, end: str | None) -> None:
    """FR-14: abbreviated years, shared years, seasons, `to date`, `ongoing`, every dash."""
    found = find_date_range(line)
    assert found is not None
    assert (found.start, found.end) == (start, end)


def test_a_season_alone_is_a_three_month_approximate_range() -> None:
    """FR-14: `Summer 2022` is June to August, flagged approximate."""
    found = find_date_range("Summer 2022")
    assert found is not None
    assert (found.start, found.end, found.approximate) == ("2022-06", "2022-08", True)


@pytest.mark.parametrize(
    "line",
    [
        "Grew revenue from 21 to 23 per cent",
        "Managed 20-30 people",
        "May to some extent",
        "Summer placement student",
        "Spring Boot and Spring Cloud",
        "Marching band '21",
        "Call 2019 0131",
    ],
)
def test_prose_is_not_a_date_range(line: str) -> None:
    """FR-14: numbers, season words and month words in prose are not ranges."""
    assert find_date_range(line) is None


_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept", "Oct", "Nov", "Dec"]


@given(
    first=st.integers(2000, 2024),
    span=st.integers(0, 5),
    start_month=st.integers(1, 12),
    end_month=st.integers(1, 12),
    apostrophe=st.sampled_from(["'", "\u2019"]),
    dash=st.sampled_from([" - ", " \u2013 ", " \u2014 ", " to ", "\u2013"]),
)
def test_abbreviated_year_round_trip(
    first: int, span: int, start_month: int, end_month: int, apostrophe: str, dash: str
) -> None:
    """FR-14 property: `Mon 'YY` ranges read back to the months they were written from."""
    last = first + span
    if last == first and end_month < start_month:
        start_month, end_month = end_month, start_month
    line = (
        f"{_MONTHS[start_month - 1]} {apostrophe}{first % 100:02d}{dash}"
        f"{_MONTHS[end_month - 1]} {apostrophe}{last % 100:02d}"
    )
    found = find_date_range(line)
    assert found is not None, line
    assert (found.start, found.end) == (f"{first}-{start_month:02d}", f"{last}-{end_month:02d}")


@given(
    year=st.integers(1990, 2030),
    start_month=st.integers(1, 12),
    end_month=st.integers(1, 12),
    dash=st.sampled_from([" - ", " \u2013 ", " to "]),
)
def test_shared_year_round_trip(year: int, start_month: int, end_month: int, dash: str) -> None:
    """FR-14 property: `Mar - Sep 2022` gives both months the one year; never a backwards range."""
    found = find_date_range(f"{_MONTHS[start_month - 1]}{dash}{_MONTHS[end_month - 1]} {year}")
    if end_month < start_month:
        assert found is None or found.start <= (found.end or found.start)
        return
    assert found is not None
    assert (found.start, found.end) == (f"{year}-{start_month:02d}", f"{year}-{end_month:02d}")


# --- qualifications -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "institution", "degree"),
    [
        ("BSc (Hons) Physics, 2:1, Marchmont University", "Marchmont University",
         "BSc (Hons) Physics, 2:1"),
        ("BA (Hons) History - First Class Honours - University of Fictionshire",
         "University of Fictionshire", "BA (Hons) History - First Class Honours"),
        ("MSc Data Science (Merit), University of Fictionshire", "University of Fictionshire",
         "MSc Data Science (Merit)"),
        ("PGCE Secondary Science, Marchmont University", "Marchmont University",
         "PGCE Secondary Science"),
        ("9 GCSEs grades A*-C including Maths and English, Ashgrove School", "Ashgrove School",
         "9 GCSEs grades A*-C including Maths and English"),
        ("A-Levels: Maths (A), Physics (B), Chemistry (B), Ashgrove Sixth Form College",
         "Ashgrove Sixth Form College", "A-Levels: Maths (A), Physics (B), Chemistry (B)"),
        ("A Levels in Biology and Chemistry | Ashgrove Sixth Form", "Ashgrove Sixth Form",
         "A Levels in Biology and Chemistry"),
        ("BTEC National Diploma in Engineering, Salford Placeholder College",
         "Salford Placeholder College", "BTEC National Diploma in Engineering"),
        ("HND Computing, Brunel Placeholder College", "Brunel Placeholder College",
         "HND Computing"),
        ("NVQ Level 2 Customer Service, Sheffield Placeholder College",
         "Sheffield Placeholder College", "NVQ Level 2 Customer Service"),
        ("Level 3 Apprenticeship in Software Development, Salford Placeholder College",
         "Salford Placeholder College", "Level 3 Apprenticeship in Software Development"),
        ("Scottish Highers: Maths (A), English (B), Kelvinbridge High School",
         "Kelvinbridge High School", "Scottish Highers: Maths (A), English (B)"),
    ],
)  # fmt: skip
def test_uk_qualifications(line: str, institution: str, degree: str) -> None:
    """FR-3: UK qualifications with grades and classifications keep institution and award apart."""
    profile = _parse(f"Pat Example\nEducation\n{line}, 2015 - 2018\n")
    assert [(e.institution, e.degree) for e in profile.education] == [(institution, degree)]
    assert (profile.education[0].start_year, profile.education[0].end_year) == (2015, 2018)


def test_institution_line_then_award_line() -> None:
    """FR-3: the institution and years on one line, the award on the line below."""
    profile = _parse(
        "Pat Example\nEducation\nUniversity of Fictionshire, 2015 - 2018\n"
        "BSc (Hons) Chemistry, 2:2\nAshgrove School    2008 - 2015\n3 A-Levels and 10 GCSEs\n"
    )
    assert [(e.institution, e.degree, e.end_year) for e in profile.education] == [
        ("University of Fictionshire", "BSc (Hons) Chemistry, 2:2", 2018),
        ("Ashgrove School", "3 A-Levels and 10 GCSEs", 2015),
    ]


# --- contact, title lines and personal lines ------------------------------------------------


@pytest.mark.parametrize(
    "postcode", ["Z1 4AB", "Z12 4AB", "Z1A 4AB", "ZZ1 4AB", "ZZ12 4AB", "ZZ1A 4AB", "ZZ14AB"]
)
def test_every_uk_postcode_shape(postcode: str) -> None:
    """FR-5: the six UK postcode shapes, with or without the space."""
    profile = _parse(f"Pat Example\n3 Specimen Road, Fictionton {postcode}\nSkills\nPython")
    assert profile.identity.postcode == postcode


@pytest.mark.parametrize(
    "phone",
    [
        "020 7946 0123",
        "(020) 7946 0123",
        "0113 496 0142",
        "(0113) 496 0142",
        "07700 900123",
        "07700 900 123",
        "07700900123",
        "+44 7700 900123",
        "+44 (0)7700 900123",
        "+44 (0) 20 7946 0123",
        "+44(0)2079460123",
        "0044 7700 900123",
        "+44 20 7946 0123",
    ],
)
def test_uk_phone_forms(phone: str) -> None:
    """FR-5: +44, 0044 and 0-prefixed numbers, with a bracketed area code or `(0)`."""
    profile = _parse(f"Pat Example\nTel: {phone}\npat@example.test\nSkills\nPython")
    assert profile.identity.phone is not None
    assert "".join(c for c in profile.identity.phone if c.isdigit()) == "".join(
        c for c in phone if c.isdigit()
    )


@given(
    subscriber=st.integers(0, 999),
    shape=st.sampled_from(
        ["07700 900{:03d}", "07700 900 {:03d}", "+44 7700 900{:03d}", "+44 (0)7700 900{:03d}",
         "020 7946 0{:03d}", "(020) 7946 0{:03d}", "+44 20 7946 0{:03d}", "0044 20 7946 0{:03d}",
         "0113 496 0{:03d}", "(0113) 496 0{:03d}"]
    ),
    before=st.sampled_from(["", "Tel: ", "Mobile: ", "T. ", "M: "]),
)  # fmt: skip
def test_phone_pattern_matches_the_whole_number(subscriber: int, shape: str, before: str) -> None:
    """FR-5 property: any Ofcom drama number in any UK form is matched whole, digits intact."""
    number = shape.format(subscriber)
    match = PHONE.search(f"{before}{number}")
    assert match is not None, number
    assert [c for c in match.group(0) if c.isdigit()] == [c for c in number if c.isdigit()]


@given(
    area=st.sampled_from(["Z", "ZZ"]),
    district=st.sampled_from(["1", "9", "12", "1A", "9W"]),
    sector=st.integers(0, 9),
    unit=st.text(alphabet="ABDEFGHJLNPQRSTUWXYZ", min_size=2, max_size=2),
    gap=st.sampled_from([" ", ""]),
)
def test_postcode_pattern_matches_every_shape(
    area: str, district: str, sector: int, unit: str, gap: str
) -> None:
    """FR-5 property: every outward and inward code shape is one postcode."""
    postcode = f"{area}{district}{gap}{sector}{unit}"
    match = POSTCODE.search(f"3 Specimen Road, Fictionton {postcode}")
    assert match is not None
    assert match.group(0) == postcode


@pytest.mark.parametrize(
    "title_line",
    [
        "Curriculum Vitae",
        "CURRICULUM VITAE",
        "Curriculum Vitae:",
        "C.V.",
        "CV",
        "Résumé",
        "Curriculum Vitae of",
    ],
)
def test_cv_title_line_is_never_the_name(title_line: str) -> None:
    """FR-5: a document title above the name is not the name."""
    profile = _parse(f"{title_line}\nPat Example\npat@example.test\nSkills\nPython")
    assert profile.identity.name == "Pat Example"


@pytest.mark.parametrize(
    "line",
    [
        "Curriculum Vitae - Pat Example",
        "Curriculum Vitae of Pat Example",
        "CV: Pat Example",
        "Name: Pat Example",
        "Full name: Pat Example",
    ],
)
def test_name_after_a_title_or_label_on_the_same_line(line: str) -> None:
    """FR-5: `Curriculum Vitae of ...` and `Name: ...` carry the name after the label."""
    profile = _parse(f"{line}\npat@example.test\n07700 900123\nSkills\nPython")
    assert profile.identity.name == "Pat Example"


_PERSONAL_LINES = [
    "Date of Birth: 14/03/1988",
    "Date of birth \u2013 14th March 1988",
    "D.O.B: 14 March 1988",
    "DOB 14.03.1988",
    "Born: 14 March 1988",
    "Nationality: British",
    "Nationality \u2013 British",
    "British national",
    "Right to work in the UK: Yes",
    "Right to work in the UK",
    "Full right to work in the UK",
    "I have the right to work in the UK without sponsorship",
    "Eligible to work in the UK",
    "Marital status: Married",
]


@pytest.mark.parametrize("line", _PERSONAL_LINES)
def test_personal_lines_are_blanked(line: str) -> None:
    """FR-5: date of birth, nationality, marital status and right-to-work lines are dropped."""
    dropped = drop_protected(f"Pat Example\n{line}\nSkills\nPython")
    assert line not in dropped.text
    assert sum(dropped.counts.values()) == 1


@pytest.mark.parametrize("line", _PERSONAL_LINES)
@pytest.mark.parametrize("section", ["Skills", "Employment History"])
def test_personal_lines_never_become_skills_or_roles(line: str, section: str) -> None:
    """FR-5: a personal line inside the skills or employment section yields no skill or role."""
    profile = _parse(
        f"Pat Example\n{section}\n{line}\nPersonal Details\n{line}\nDriving licence: full, clean\n"
    )
    assert profile.skills == []
    assert profile.roles == []


@pytest.mark.parametrize(
    "line",
    [
        "Led a team of 29 engineers",
        "Born-digital archive migration",
        "Single-page applications in React",
        "National Grid data platform",
        "Worked on right-to-work checks for the onboarding product",
    ],
)
def test_ordinary_lines_are_not_blanked(line: str) -> None:
    """FR-5: prose that merely holds a personal-sounding word is kept."""
    assert drop_protected(line).text == line


# --- role headers ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("block", "title", "employer"),
    [
        ("Northwind Traders Ltd\nData Analyst    Jan 2020 - Mar 2022", "Data Analyst",
         "Northwind Traders Ltd"),
        ("Data Analyst\nNorthwind Traders Ltd    Jan 2020 - Mar 2022", "Data Analyst",
         "Northwind Traders Ltd"),
        ("Jan 2020 - Mar 2022\nData Analyst (Band 6)\nRidgeway NHS Trust",
         "Data Analyst (Band 6)", "Ridgeway NHS Trust"),
        ("Data Analyst (Grade 7), Fictional Borough Council\nJan 2020 - Mar 2022",
         "Data Analyst (Grade 7)", "Fictional Borough Council"),
        ("Data Analyst - Northwind Traders Ltd (12 month contract)\nJan 2020 - Mar 2022",
         "Data Analyst", "Northwind Traders Ltd"),
        ("Data Analyst, Northwind Traders Ltd (maternity cover)  Jan 2020 - Mar 2022",
         "Data Analyst", "Northwind Traders Ltd"),
        ("Data Analyst,\nNorthwind Traders Ltd\nJan 2020 - Mar 2022", "Data Analyst",
         "Northwind Traders Ltd"),
        ("Northwind Traders Ltd, Leeds\nData Analyst\nJan 2020 - Mar 2022", "Data Analyst",
         "Northwind Traders Ltd, Leeds"),
    ],
)  # fmt: skip
def test_role_header_shapes(block: str, title: str, employer: str) -> None:
    """FR-3: employer and title on separate lines, bands and grades, contract qualifiers."""
    profile = _parse(f"Pat Example\nEmployment History\n{block}\n- Built weekly reports.\n")
    assert [(r.title, r.employer, r.start, r.end) for r in profile.roles] == [
        (title, employer, "2020-01", "2022-03")
    ]


@pytest.mark.parametrize(
    "header",
    [
        "Career break",
        "Career Break - travelling",
        "Career break (caring responsibilities)",
        "Sabbatical, travelling in South America",
        "Maternity leave",
        "Parental leave",
        "Gap year",
    ],
)
def test_breaks_are_not_roles(header: str) -> None:
    """FR-3: a career break, sabbatical or leave entry is not a role and hides no neighbour."""
    profile = _parse(
        "Pat Example\nCareer History\nData Analyst, Northwind Traders Ltd\nJan 2022 - Present\n"
        f"- Built reports.\n{header}\nJan 2020 - Dec 2021\n"
        "Junior Analyst, Fictional Bank plc\nJan 2018 - Dec 2019\n- Ran the month end.\n"
    )
    assert [r.employer for r in profile.roles] == ["Northwind Traders Ltd", "Fictional Bank plc"]
    assert profile.roles[0].description == "Built reports."


# --- skills ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "block",
    [
        "Skill | Level | Years\nPython | Advanced | 6\nData modelling | Intermediate | 3 years",
        "Python          Advanced       6 years\nData modelling  Intermediate   3+ years",
        "Python\tExpert\t6 yrs\nData modelling\tWorking knowledge\t3",
        "Python - Advanced\nData modelling - Intermediate",
        "Python (Advanced), Data modelling (Intermediate)",
        "Python: 4/5\nData modelling: 3/5",
        "Python \u2605\u2605\u2605\u2605\u2606\nData modelling \u2605\u2605\u2605\u2606\u2606",
    ],
)
def test_skills_matrix_keeps_the_skill_and_drops_level_and_years(block: str) -> None:
    """FR-13: a skills table or rated list gives the skills, not the levels, years or headers."""
    profile = _parse(f"Pat Example\nKey Skills\n{block}\n")
    assert [s.skill.label for s in profile.skills] == ["Python", "Data modelling"]


def test_group_labels_above_bulleted_skills_are_not_skills() -> None:
    """FR-13: in a skills-based CV the label above each bulleted group is not itself a skill."""
    profile = _parse(
        "Pat Example\nKey Skills\nProgramming\n- Python\n- SQL\nLeadership\n- Team leadership\n"
    )
    assert [s.skill.label for s in profile.skills] == ["Python", "SQL", "Team leadership"]


# --- robustness -----------------------------------------------------------------------------

_LINES = [
    "Pat Example", "Curriculum Vitae", "EMPLOYMENT HISTORY:", "Key Skills", "Education", "-----",
    "Data Analyst, Northwind Traders Ltd", "Sept 2021 \u2013 Present", "Mar \u2013 Sep 2022",
    "Summer 2022", "Career break", "Northwind Traders Ltd", "Data Analyst (Band 6)",
    "BSc (Hons) Physics, 2:1, Marchmont University", "University of Fictionshire, 2015 - 2018",
    "Python     Advanced     6", "Skill | Level | Years", "Interests: chess", "07700 900123",
    "Date of Birth: 14/03/1988", "References available on request", "- Built reports.", "",
    "SKILLS                 PROFILE", "Python                 Engineer with six years",
]  # fmt: skip


@settings(max_examples=150, deadline=None)
@given(st.lists(st.sampled_from(_LINES), max_size=25))
def test_any_order_of_cv_lines_parses_without_error_and_with_ordered_dates(
    lines: list[str],
) -> None:
    """FR-3 property: no arrangement of CV lines raises, yields a backwards role, an unverified
    field, or leaks a date of birth."""
    profile = _parse("\n".join(lines))
    assert all(role.end is None or role.start <= role.end for role in profile.roles)
    assert all(role.title.strip() and role.employer.strip() for role in profile.roles)
    assert "14/03/1988" not in profile.model_dump_json()
