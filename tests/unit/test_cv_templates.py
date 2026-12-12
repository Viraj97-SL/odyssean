"""FR-34, FR-5, C08: layout-hostile CV templates (two-column, table, sidebar) with ground truth
and protected-attribute content."""

import json
from pathlib import Path

import pdfplumber
import pytest
from cvgen.protected import protected_content
from cvgen.templates import TEMPLATES, TemplateFiles, write_template

from odyssean.metrics.personas import PERSONAS, PersonaSpec, is_synthetic


def _squash(text: str) -> str:
    return "".join(text.split())


def _naive(path: Path) -> str:
    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def _cropped(path: Path, truth: dict[str, object]) -> tuple[str, str]:
    """Text of the left and right of the column boundary, page by page, read in column order."""
    x = float(truth["column_boundary_x"])  # type: ignore[arg-type]
    left: list[str] = []
    right: list[str] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            left.append(page.crop((0, 0, x, page.height)).extract_text() or "")
            right.append(page.crop((x, 0, page.width, page.height)).extract_text() or "")
    return "\n".join(left), "\n".join(right)


def _bullets(persona: PersonaSpec) -> list[str]:
    return [b for role in persona.roles for b in role.bullets]


@pytest.fixture(scope="module", params=TEMPLATES)
def rendered(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> tuple[str, PersonaSpec, TemplateFiles, dict[str, object]]:
    name: str = request.param
    persona = PERSONAS[1]
    files = write_template(persona, name, tmp_path_factory.mktemp(name))
    return name, persona, files, json.loads(files.truth.read_text(encoding="utf-8"))


def test_two_column_template_interleaves_naively(tmp_path: Path) -> None:
    """FR-34: plain top-to-bottom extraction of a two-column CV scrambles wrapped text from the
    right column with lines of the left one; reading each column on its own recovers it."""
    persona = PERSONAS[1]
    files = write_template(persona, "two_column", tmp_path)
    truth = json.loads(files.truth.read_text(encoding="utf-8"))
    naive = _squash(_naive(files.pdf))
    left, right = _cropped(files.pdf, truth)
    broken = [b for b in _bullets(persona) if _squash(b) not in naive]
    assert broken, "naive extraction should have interleaved at least one wrapped bullet"
    assert all(_squash(b) in _squash(right) for b in _bullets(persona))
    assert all(_squash(s) in _squash(left) for s in persona.skills)


def test_table_template_puts_dates_and_titles_on_one_line(tmp_path: Path) -> None:
    """FR-34: table cells merge into a single extracted line, unlike the single-column CV."""
    persona = PERSONAS[1]
    files = write_template(persona, "table", tmp_path)
    lines = _naive(files.pdf).splitlines()
    role = persona.roles[0]
    assert any(role.title in line and role.start[:4] in line for line in lines)


def test_sidebar_has_photo_placeholder_and_columns_read_cleanly(tmp_path: Path) -> None:
    """FR-5: the sidebar template carries a photo placeholder; its columns carry ground truth."""
    persona = PERSONAS[2]
    files = write_template(persona, "sidebar", tmp_path)
    truth = json.loads(files.truth.read_text(encoding="utf-8"))
    left, right = _cropped(files.pdf, truth)
    assert "PHOTO" in _squash(left)
    assert truth["protected"]["photo_placeholder"] == "PHOTO"
    assert all(_squash(b) in _squash(right) for b in _bullets(persona))


def test_every_template_carries_ground_truth_and_protected_content(
    rendered: tuple[str, PersonaSpec, TemplateFiles, dict[str, object]],
) -> None:
    """FR-34, FR-5: base ground truth is present in the extracted text and so are the protected
    attributes the parser must drop, all declared in the truth file."""
    name, persona, files, truth = rendered
    assert truth["template"] == name
    assert truth["synthetic"] is True
    if "column_boundary_x" in truth:
        text = _squash("\n".join(_cropped(files.pdf, truth)))
    else:
        text = _squash(_naive(files.pdf))
    for item in [persona.summary, *persona.skills, persona.name, *_bullets(persona)]:
        assert _squash(item) in text
    protected = protected_content(persona)
    expected = json.loads(json.dumps(protected.as_truth()))
    if name != "sidebar":
        del expected["photo_placeholder"]
    assert truth["protected"] == expected
    for value in (protected.dob, protected.marital_status, protected.nationality):
        assert _squash(value) in text
    for referee in protected.referees:
        assert _squash(referee.email) in text
        assert _squash(referee.phone) in text
    assert ("PHOTO" in text) == (name == "sidebar")


def test_protected_values_are_synthetic_and_vary_by_persona() -> None:
    """NFR-8: referee contact details sit in fiction-reserved ranges; personas differ."""
    seen = set()
    for persona in PERSONAS:
        protected = protected_content(persona)
        for referee in protected.referees:
            assert is_synthetic(referee.canary("email"))
            assert is_synthetic(referee.canary("phone"))
        seen.add((protected.dob, protected.marital_status, protected.nationality))
    assert len(seen) == len(PERSONAS)


def test_template_rendering_is_deterministic(tmp_path: Path) -> None:
    """Committed fixtures must be reproducible byte for byte."""
    for name in TEMPLATES:
        first = write_template(PERSONAS[0], name, tmp_path / "a")
        second = write_template(PERSONAS[0], name, tmp_path / "b")
        assert first.pdf.read_bytes() == second.pdf.read_bytes(), name
        assert first.truth.read_bytes() == second.truth.read_bytes(), name


def test_unknown_template_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown template"):
        write_template(PERSONAS[0], "fancy", tmp_path)
