"""SPEC-006 FR-22, A4: the snapshot's scope wording and the separately reported AI/ML figure."""

from odyssean.domain.role_scope import RoleScope
from odyssean.snapshot.aggregates import build_snapshot_data
from odyssean.snapshot.attribution import BRAND_LINE, brand_line, build_notes
from odyssean.snapshot.charts import headline_title
from odyssean.snapshot.models import SnapshotData
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.render import render_linkedin, subject_line
from odyssean.snapshot.rows import PostingRow
from odyssean.snapshot.summary import build_sections, headline, withheld_titles
from snapshot_helpers import WEEK, many, source_policy

GH = source_policy("greenhouse", attribution="Job data from public Greenhouse job boards")
LINKEDIN_LIMIT = 3000


def _rows() -> list[PostingRow]:
    return (
        many(40, role_family="ml_engineer")
        + many(30, role_family="data_scientist")
        + many(50, role_family="software_engineer")
        + many(30, role_family="network_engineer")
        + many(50, role_family="other")
    )


def _data(scope: RoleScope | None = None, rows: list[PostingRow] | None = None) -> SnapshotData:
    params = SnapshotParams(week=WEEK) if scope is None else SnapshotParams(WEEK, role_scope=scope)
    return build_snapshot_data(rows if rows is not None else _rows(), params)


def _labels(data: SnapshotData) -> dict[str, int | None]:
    return {cell.label: cell.n for cell in data.role_family.cells}


def _linkedin(data: SnapshotData) -> str:
    notes = build_notes(data, included=[GH], source_counts={"greenhouse": 200})
    return render_linkedin(data, notes, LINKEDIN_LIMIT)


def test_the_default_snapshot_keeps_the_ai_ml_scope_and_wording() -> None:
    """FR-22, A4: without the setting the snapshot reads as it did before SPEC-006."""
    data = _data()
    assert data.role_scope is RoleScope.AI_ML
    assert "200 open UK AI and ML roles" in headline(data)
    assert subject_line(data) == f"Westwatch: UK AI/ML Jobs Weekly, {WEEK}"
    assert brand_line(data.role_scope) == BRAND_LINE == "Westwatch · UK AI/ML Jobs Weekly"
    assert headline_title(data) == "This week in UK AI/ML hiring"
    assert [s.key for s in build_sections(data)][:2] == ["roles", "skills"]
    text = _linkedin(data)
    assert "counts open UK AI and ML roles" in text
    assert "IT and AI/ML" not in text


def test_the_ai_ml_scope_counts_it_families_as_other() -> None:
    """A4: the historical role-family series does not change: IT families stay in `other`."""
    data = _data(RoleScope.AI_ML)
    assert _labels(data) == {"other": 130, "ml_engineer": 40, "data_scientist": 30}
    metrics = {series.metric for series in data.trends}
    assert "role_family_share:other" in metrics
    assert "role_family_share:software_engineer" not in metrics


def test_the_it_scope_words_the_snapshot_as_uk_it_and_ai_ml() -> None:
    """FR-22: headline, subject, brand line, chart title and method note use the widened scope."""
    data = _data(RoleScope.IT)
    assert data.role_scope is RoleScope.IT
    assert "200 open UK IT and AI/ML roles" in headline(data)
    assert subject_line(data) == f"Westwatch: UK IT and AI/ML Jobs Weekly, {WEEK}"
    assert brand_line(data.role_scope) == "Westwatch · UK IT and AI/ML Jobs Weekly"
    assert headline_title(data) == "This week in UK IT and AI/ML hiring"
    text = _linkedin(data)
    assert text.startswith("Westwatch · UK IT and AI/ML Jobs Weekly\n")
    assert "counts open UK IT and AI/ML roles" in text
    assert "AI and ML roles" not in text


def test_the_it_scope_breaks_out_it_families_with_readable_names() -> None:
    """FR-22: IT families are their own cells and are named as in the UI."""
    data = _data(RoleScope.IT)
    assert _labels(data)["software_engineer"] == 50
    assert _labels(data)["network_engineer"] == 30
    roles = next(s for s in build_sections(data) if s.key == "roles")
    assert "Software engineer: 25% (n=50)" in roles.lines
    assert "Network engineer: 15% (n=30)" in roles.lines


def test_the_it_scope_reports_the_ai_ml_figure_separately() -> None:
    """FR-22: AI/ML roles stay a figure of their own, right after the headline."""
    sections = build_sections(_data(RoleScope.IT))
    assert sections[0].key == "ai_ml"
    assert sections[0].title == "AI/ML roles"
    assert sections[0].lines == ("AI/ML roles: 35% (n=70)",)


def test_the_ai_ml_figure_is_withheld_when_one_of_its_cells_is() -> None:
    """FR-38: the separate figure never reveals a suppressed family by subtraction."""
    rows = (
        many(40, role_family="ml_engineer")
        + many(5, role_family="mlops")
        + many(60, role_family="software_engineer")
        + many(45, role_family="other")
    )
    data = _data(RoleScope.IT, rows)
    assert any(c.suppressed for c in data.role_family.cells)
    assert "ai_ml" not in [s.key for s in build_sections(data)]
    assert "AI/ML roles" in withheld_titles(data)
    assert "AI/ML roles:" not in _linkedin(data)


def test_the_ai_ml_section_is_absent_when_no_ai_ml_family_is_present() -> None:
    """FR-22: a week with no AI/ML posting has no AI/ML line, not a zero."""
    data = _data(RoleScope.IT, many(100, role_family="software_engineer"))
    assert "ai_ml" not in [s.key for s in build_sections(data)]
