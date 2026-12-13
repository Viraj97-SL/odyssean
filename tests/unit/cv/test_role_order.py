"""FR-3, EXP-009 round 2: title versus employer is decided by evidence, not by one keyword list.

Held-out 2 showed two failures of the old rule (an organisation keyword in either half): an
`Employer | Title` header was read the wrong way round, and a title that contains an organisation
word (`Systems Administrator`) was read as the employer. The tests use small inputs and name no
template.
"""

import pytest

from odyssean.cv.parse import parse_cv_text
from odyssean.cv.titles import is_title_like, organisation_strength
from odyssean.profile.models import CandidateProfile


def _roles(*headers: str) -> list[tuple[str, str]]:
    body = "".join(f"{h}\n- Did work.\n" for h in headers)
    text = f"Ada Example\nada@example.net\nExperience\n{body}Skills\nPython\n"
    profile: CandidateProfile = parse_cv_text(
        text, source_file_hash="0" * 64, parse_method="pdfplumber"
    )
    return [(r.title, r.employer) for r in profile.roles]


@pytest.mark.parametrize(
    "header",
    ["Brackenridge Dynamics | Senior Data Scientist 03/2020 - 06/2022"],
)
def test_employer_first_order_is_read_from_the_title_word(header: str) -> None:
    """FR-3: `Employer | Title` is detected because the second half names a job title."""
    assert _roles(header) == [("Senior Data Scientist", "Brackenridge Dynamics")]


def test_title_containing_an_organisation_word_stays_the_title() -> None:
    """FR-3: `Systems Administrator` is a title, whatever organisation words it contains."""
    assert _roles("Systems Administrator, Dunmore Biscuits 01/2019 - 02/2021") == [
        ("Systems Administrator", "Dunmore Biscuits")
    ]


def test_order_of_a_document_applies_to_ambiguous_roles() -> None:
    """FR-3: when one role fixes the order, a role with no evidence of its own follows it."""
    roles = _roles(
        "Pellew Hartley | Data Engineer 01/2021 - 06/2022",
        "Marsh Quillfeather | Cobalt Mooring 01/2018 - 12/2020",
    )
    assert roles[0] == ("Data Engineer", "Pellew Hartley")
    assert roles[1] == ("Cobalt Mooring", "Marsh Quillfeather")


def test_legal_form_marks_the_employer_when_no_title_word_is_present() -> None:
    """FR-3: `Ltd`, `plc` or `University` outweigh the default order."""
    assert _roles("Northwind Traders Ltd | Quant 01/2021 - 06/2022") == [
        ("Quant", "Northwind Traders Ltd")
    ]


def test_title_first_stays_the_default() -> None:
    assert _roles("Machine Learning Engineer, Northwind Labs 01/2021 - 06/2022") == [
        ("Machine Learning Engineer", "Northwind Labs")
    ]


@pytest.mark.parametrize(
    "text", ["Senior Data Scientist", "Systems Administrator", "Research Intern", "Team Lead"]
)
def test_title_lexicon(text: str) -> None:
    assert is_title_like(text)


@pytest.mark.parametrize("text", ["Dunmore Biscuits", "Northwind Labs", "Acme Ltd"])
def test_employers_are_not_titles(text: str) -> None:
    assert not is_title_like(text)


def test_organisation_strength_ranks_legal_forms_above_soft_words() -> None:
    assert organisation_strength("Acme Ltd") > organisation_strength("Northwind Labs") > 0
    assert organisation_strength("Dunmore Biscuits") == 0
