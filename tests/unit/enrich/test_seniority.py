"""FR-22 (AC-22): seniority from title and description rules."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from atalanta.domain.job import Seniority
from atalanta.enrich.seniority import SeniorityMatch, classify_seniority

S = Seniority
TITLES: list[tuple[str, Seniority]] = [
    ("Junior Data Scientist", S.JUNIOR),
    ("Staff ML Engineer", S.LEAD_PLUS),
    ("Head of AI", S.LEAD_PLUS),
    ("Data Scientist", S.UNKNOWN),
    ("Machine Learning Intern", S.INTERN),
    ("Data Science Internship (Summer 2027)", S.INTERN),
    ("Industrial Placement - ML Engineer", S.INTERN),
    ("Apprentice Data Analyst", S.INTERN),
    ("Working Student, AI", S.INTERN),
    ("Graduate Data Scientist", S.JUNIOR),
    ("Entry-Level ML Engineer", S.JUNIOR),
    ("Entry Level Data Analyst", S.JUNIOR),
    ("Jr. Data Engineer", S.JUNIOR),
    ("Jnr Analyst", S.JUNIOR),
    ("Early Career Machine Learning Engineer", S.JUNIOR),
    ("Data Engineer I", S.JUNIOR),
    ("Data Scientist II", S.MID),
    ("Mid-Level Data Scientist", S.MID),
    ("Mid Level ML Engineer", S.MID),
    ("Senior Machine Learning Engineer", S.SENIOR),
    ("Sr. Data Scientist", S.SENIOR),
    ("Snr Data Engineer", S.SENIOR),
    ("Data Scientist III", S.SENIOR),
    ("Senior Product Manager, AI", S.SENIOR),
    ("Lead Data Scientist - Pricing", S.LEAD_PLUS),
    ("Tech Lead, Machine Learning", S.LEAD_PLUS),
    ("Principal Data Engineer", S.LEAD_PLUS),
    ("Staff Research Scientist", S.LEAD_PLUS),
    ("Distinguished Engineer", S.LEAD_PLUS),
    ("Director of Data Science", S.LEAD_PLUS),
    ("VP, Machine Learning", S.LEAD_PLUS),
    ("Vice President of AI", S.LEAD_PLUS),
    ("Chief Data Officer", S.LEAD_PLUS),
    ("Engineering Manager, ML Platform", S.LEAD_PLUS),
    ("Data Science Manager", S.LEAD_PLUS),
    ("Senior Engineering Manager", S.LEAD_PLUS),
    ("Senior Lead Engineer", S.LEAD_PLUS),
    ("Lead Generation Specialist", S.UNKNOWN),
    ("Internal Tools Engineer", S.UNKNOWN),
    ("International Data Analyst", S.UNKNOWN),
    ("Postgraduate Researcher", S.UNKNOWN),
    ("Product Manager", S.UNKNOWN),
    ("", S.UNKNOWN),
]


@pytest.mark.parametrize(("title", "expected"), TITLES)
def test_title_rules(title: str, expected: Seniority) -> None:
    """AC-22: titles map to the expected level."""
    assert classify_seniority(title).level == expected


def test_ac22_examples() -> None:
    """AC-22: junior, lead_plus, lead_plus and unknown for the four named cases."""
    levels = [
        classify_seniority(t).level
        for t in ["Junior Data Scientist", "Staff ML Engineer", "Head of AI", "Data Scientist"]
    ]
    assert levels == [S.JUNIOR, S.LEAD_PLUS, S.LEAD_PLUS, S.UNKNOWN]


def test_title_wins_over_description() -> None:
    """FR-22: a title cue is never overridden by the description."""
    match = classify_seniority("Senior Data Scientist", "Graduate scheme, no experience needed.")
    assert match == SeniorityMatch(S.SENIOR, "senior", "title")


@pytest.mark.parametrize(
    ("description", "expected", "rule"),
    [
        ("This is an entry-level role open to recent graduates.", S.JUNIOR, "junior"),
        ("A 12 month internship for students.", S.INTERN, "intern"),
        ("We need a senior-level engineer to own our platform.", S.SENIOR, "senior"),
        ("Requires 5+ years of experience building models.", S.SENIOR, "years"),
        ("Minimum 3 years' experience with Python.", S.MID, "years"),
        ("2-4 years of relevant experience.", S.MID, "years"),
        ("0-1 years experience is fine.", S.JUNIOR, "years"),
        ("5+ years in ML and 2 years of experience with Spark.", S.SENIOR, "years"),
        ("Great culture, free lunch, flexible hours.", S.UNKNOWN, None),
    ],
)
def test_description_fallback(description: str, expected: Seniority, rule: str | None) -> None:
    """FR-22: with no title cue, the description is read for explicit level words and years."""
    match = classify_seniority("Data Scientist", description)
    assert match.level == expected
    assert match.rule == rule
    assert match.source == ("description" if rule else "none")


def test_years_are_read_only_near_the_word_experience() -> None:
    """FR-22: '10 years' of company history is not a requirement."""
    assert classify_seniority("Data Scientist", "We were founded 10 years ago.").level == S.UNKNOWN


@given(
    st.sampled_from(["Data Scientist", "ML Engineer", "Data Analyst", "AI Engineer"]),
    st.sampled_from(
        [
            ("Junior", S.JUNIOR),
            ("Senior", S.SENIOR),
            ("Principal", S.LEAD_PLUS),
            ("Intern", S.INTERN),
        ]
    ),
)
def test_prefix_sets_level(base: str, prefix: tuple[str, Seniority]) -> None:
    """FR-22 property: a clear cue in front of a neutral title decides the level, in any case."""
    word, level = prefix
    for text in (f"{word} {base}", f"{word.upper()} {base.lower()}", f"{base} - {word}"):
        assert classify_seniority(text).level == level


@given(st.text(max_size=200), st.one_of(st.none(), st.text(max_size=400)))
def test_total_on_arbitrary_input(title: str, description: str | None) -> None:
    """FR-22 property: never raises and always returns a Seniority value."""
    assert classify_seniority(title, description).level in set(Seniority)
