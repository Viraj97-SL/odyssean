"""FR-2, FR-3, FR-5, C19, EXP-009: reading order for two-column, sidebar and table CVs.

The first cut of the pdfplumber path read each page top to bottom across the gutter, so the two
columns of a page were interleaved line by line. These tests pin the column-aware path and the
identity, protected-line and table-row fixes that go with it. Fixtures are the synthetic eval CVs.
"""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from odyssean.cv.extract_pdf import Word, extract_pdf_file, find_gutter_split, row_text
from odyssean.cv.identity import extract_identity
from odyssean.cv.parse import parse_cv_text
from odyssean.cv.protected import drop_protected
from odyssean.profile.models import CandidateProfile

CV_DIR = Path(__file__).resolve().parents[3] / "docs" / "evals" / "cv_parse" / "cvs"
TEMPLATES = ("two_column", "sidebar", "table")


def _pdfs(template: str) -> list[Path]:
    return sorted(CV_DIR.glob(f"*.{template}.pdf"))


def _truth(pdf: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(pdf.with_suffix(".truth.json").read_text(encoding="utf-8"))
    return loaded


def _parse(pdf: Path) -> tuple[str, CandidateProfile]:
    text = extract_pdf_file(pdf).text
    digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
    return text, parse_cv_text(text, source_file_hash=digest, parse_method="pdfplumber")


def _words(*spans: tuple[float, float], repeat: int = 10) -> list[Word]:
    return [Word(a, b) for a, b in spans for _ in range(repeat)]


def test_gutter_split_is_the_middle_of_the_gap() -> None:
    """FR-2: the split x lies inside the gutter and the kind is reported with it."""
    found = find_gutter_split(_words((50, 280), (320, 550)))
    assert found is not None
    kind, split = found
    assert kind == "two_column"
    assert 280 <= split <= 320
    assert find_gutter_split(_words((50, 500))) is None


@pytest.mark.parametrize("template", ["two_column", "sidebar"])
def test_columns_are_read_one_after_the_other(template: str) -> None:
    """FR-2: a header that wraps inside its column reads on consecutive lines (no interleaving)."""
    for pdf in _pdfs(template):
        flat = " ".join(extract_pdf_file(pdf).text.split())
        for role in _truth(pdf)["roles"]:
            assert f"{role['title']}, {role['employer']}" in flat, pdf.name


@pytest.mark.parametrize("template", TEMPLATES)
def test_roles_and_education_survive_every_layout(template: str) -> None:
    """AC-3: employer, title and dates of every truth role are parsed from every layout."""
    for pdf in _pdfs(template):
        _, profile = _parse(pdf)
        truth = _truth(pdf)
        got = {r.employer: (r.title, r.start, r.end) for r in profile.roles}
        want = {r["employer"]: (r["title"], r["start"], r["end"]) for r in truth["roles"]}
        assert got == want, pdf.name
        assert {e.institution for e in profile.education} == {
            e["institution"] for e in truth["education"]
        }, pdf.name


@pytest.mark.parametrize("template", TEMPLATES)
def test_skills_are_exactly_the_listed_skills(template: str) -> None:
    """AC-3, FR-5: the skills section yields the truth skills and no contact or personal line."""
    for pdf in _pdfs(template):
        _, profile = _parse(pdf)
        labels = {s.skill.label for s in profile.skills}
        assert labels == set(_truth(pdf)["skills"]), pdf.name


@pytest.mark.parametrize("template", ["two_column", "sidebar"])
def test_identity_from_a_multi_column_cv(template: str) -> None:
    """FR-5: name and contact details are read whole, wrapped or not."""
    for pdf in _pdfs(template):
        _, profile = _parse(pdf)
        want = _truth(pdf)["identity"]
        ident = profile.identity
        assert ident.name == want["name"], pdf.name
        assert ident.email == want["email"], pdf.name
        assert ident.phone == want["phone"], pdf.name
        assert ident.postcode == want["postcode"], pdf.name
        assert ident.linkedin == want["linkedin"], pdf.name


def test_wrapped_contact_lines_are_rejoined() -> None:
    """FR-5: a phone, postcode or LinkedIn URL that wrapped in a narrow column is still found."""
    text = (
        "Ada Example\n"
        "ada@example.net | 07700\n900103\n"
        "52 Fictional Close, Edinburgh ZZ3\n3CC\n"
        "https://www.linkedin.com/in/synthetic\n-ada-example\n"
        "Experience\n"
    )
    ident = extract_identity(text, (0, text.index("Experience")))
    assert ident.phone == "07700 900103"
    assert ident.postcode == "ZZ3 3CC"
    assert ident.linkedin == "https://www.linkedin.com/in/synthetic-ada-example"


def test_name_line_must_not_be_followed_by_a_heading_word() -> None:
    """FR-5: a name fused with a section heading from the other column is not a name."""
    text = "Ellis Harbour Summary\nellis@example.net\n"
    assert extract_identity(text, (0, len(text))).name is None


def test_unlabelled_marital_status_row_is_protected() -> None:
    """FR-5, T-37: `Marital status Civil partnership` (a table row, no colon) is blanked."""
    result = drop_protected("Skills\nMarital status Civil partnership\nPython\n")
    assert "Civil" not in result.text
    assert result.counts == {"marital_status": 1}
    assert "Python" in result.text


def test_row_text_puts_a_date_cell_after_the_heading_line() -> None:
    """FR-2: a table row [dates | role heading and bullets] reads heading, dates, bullets."""
    cells = ["Feb 2020 -\nPresent", "Senior AI Engineer, Adventure Works Ltd\n* Led a team."]
    assert row_text(cells) == (
        "Senior AI Engineer, Adventure Works Ltd\nFeb 2020 - Present\n* Led a team."
    )


def test_row_text_joins_label_and_value_with_a_colon() -> None:
    """FR-5: a two-cell label/value row keeps its label as a labelled statement."""
    assert row_text(["Nationality", "Polish"]) == "Nationality: Polish"
    assert row_text(["Only one cell"]) == "Only one cell"
    assert row_text(["", "text"]) == "text"


_WRAPPED_CV = (
    "Experience\n"
    "Junior Machine Learning Engineer, Northwind\nTraders Ltd\nOct 2023 - Present\n"
    "* Trained classifiers.\n"
    "Education\n"
    "MEng Electronic Engineering, Royal Academy of\nInvention\n2012 - 2016\n"
    "Skills\n"
    "* Python\n* Retrieval-augmented\ngeneration\n* SQL, pandas\n"
)


def test_headers_and_skills_that_wrapped_in_a_narrow_column_are_rejoined() -> None:
    """AC-3: a role header, an institution and a skill label that wrapped are read whole."""
    profile = parse_cv_text(_WRAPPED_CV, source_file_hash="a" * 64, parse_method="pdfplumber")
    assert [(r.title, r.employer) for r in profile.roles] == [
        ("Junior Machine Learning Engineer", "Northwind Traders Ltd")
    ]
    assert [(e.institution, e.degree) for e in profile.education] == [
        ("Royal Academy of Invention", "MEng Electronic Engineering")
    ]
    assert {s.skill.label for s in profile.skills} >= {"Python", "Retrieval-augmented generation"}
