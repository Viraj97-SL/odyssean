"""FR-3, FR-5, C24: deterministic section splitting, with ground truth from the C07 personas."""

import string

from cvgen.layout import blocks
from hypothesis import given
from hypothesis import strategies as st

from odyssean.cv.offsets import normalise
from odyssean.cv.sections import HEADING_ALIASES, SectionKind, split_sections
from odyssean.metrics.personas import PERSONAS, PersonaSpec


def _text(persona: PersonaSpec) -> str:
    return "\n".join(block.text for block in blocks(persona))


def _body(text: str, start: int, end: int) -> str:
    return text[start:end]


def test_persona_sections_match_ground_truth() -> None:
    """Every persona splits into summary, experience, education, skills in order, and each
    section holds exactly its ground-truth content."""
    for persona in PERSONAS:
        text = _text(persona)
        result = split_sections(text)
        assert [s.kind for s in result.sections] == ["summary", "experience", "education", "skills"]
        by_kind = {s.kind: _body(text, s.start, s.end) for s in result.sections}
        assert by_kind["summary"] == persona.summary
        for role in persona.roles:
            assert role.employer in by_kind["experience"]
            assert all(bullet in by_kind["experience"] for bullet in role.bullets)
        for entry in persona.education:
            assert entry.institution in by_kind["education"]
        assert all(skill in by_kind["skills"] for skill in persona.skills)
        assert persona.email in _body(text, *result.preamble)
        assert persona.email not in "".join(by_kind.values())


def test_referee_section_is_dropped_but_following_sections_survive() -> None:
    """FR-5: referee contact details never appear in any section; later sections still do."""
    text = (
        "Pat Example\nSummary\nBuilds models.\nReferees\nJo Placeholder, 020 7946 0999\n"
        "jo@example.com\nSkills\nPython"
    )
    result = split_sections(text)
    assert [s.kind for s in result.sections] == ["summary", "skills"]
    assert result.dropped == ("referees",)
    joined = "".join(_body(text, s.start, s.end) for s in result.sections)
    assert "Placeholder" not in joined
    assert "jo@example.com" not in joined
    assert _body(text, result.sections[1].start, result.sections[1].end) == "Python"


def test_inline_heading_body_and_heading_decoration() -> None:
    """`Skills: Python, SQL` opens a skills section whose body starts after the colon."""
    text = "Name\nTECHNICAL SKILLS:  Python, SQL\nWork   Experience -\nAnalyst, Acme"
    result = split_sections(text)
    assert [s.kind for s in result.sections] == ["skills", "experience"]
    assert _body(text, result.sections[0].start, result.sections[0].end) == "Python, SQL"


def test_long_lines_and_unknown_headings_are_not_headings() -> None:
    """A sentence that merely starts with a heading word is body text."""
    text = "Summary\nSkills in Python and a long history of building things for people here"
    result = split_sections(text)
    assert [s.kind for s in result.sections] == ["summary"]


def test_no_headings_gives_only_a_preamble() -> None:
    result = split_sections("Just a blob of text\nwith no headings")
    assert result.sections == ()
    assert result.preamble == (0, len("Just a blob of text\nwith no headings"))


def test_offsets_map_to_normalised_text() -> None:
    """Section offsets are in extracted text; `to_normalised` gives the normalised offsets that
    FR-4 span verification uses."""
    text = "Name\nSkills\nPython \u00a0 and\n  SQL"
    section = split_sections(text).sections[0]
    norm = normalise(text)
    start, end = norm.to_normalised(section.start), norm.to_normalised(section.end)
    assert norm.text[start:end] == "Python and SQL"


_CANONICAL: dict[SectionKind, str] = {
    "summary": "summary",
    "experience": "experience",
    "education": "education",
    "skills": "skills",
    "projects": "projects",
}


@given(
    kind=st.sampled_from(sorted(_CANONICAL)),
    data=st.data(),
    trail=st.text(alphabet=":-_. ", max_size=3),
)
def test_heading_case_and_punctuation_do_not_change_the_kind(
    kind: SectionKind, data: st.DataObject, trail: str
) -> None:
    """Any alias, in any letter case with trailing punctuation, yields the same section kind."""
    aliases = sorted(a for a, k in HEADING_ALIASES.items() if k == kind)
    alias = data.draw(st.sampled_from(aliases))
    mixed = "".join(c.upper() if data.draw(st.booleans()) else c.lower() for c in alias)
    text = f"Header line\n{mixed}{trail}\nbody text here"
    result = split_sections(text)
    assert [s.kind for s in result.sections] == [kind]
    assert text[result.sections[0].start : result.sections[0].end] == "body text here"


@given(st.text(alphabet=string.ascii_letters + " \n:", max_size=200))
def test_splitter_never_raises_and_offsets_are_ordered(text: str) -> None:
    result = split_sections(text)
    last = 0
    for section in result.sections:
        assert last <= section.start <= section.end <= len(text)
        last = section.end
