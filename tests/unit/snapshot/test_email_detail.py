"""FR-41, FR-37, FR-38 (AC-41a): ranked lists, pay by group and top employers in the email."""

from __future__ import annotations

from odyssean.snapshot.aggregates import build_snapshot_data
from odyssean.snapshot.attribution import build_notes
from odyssean.snapshot.models import SnapshotData
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.render import render_snapshot
from odyssean.snapshot.rows import PostingRow
from odyssean.snapshot.store import flatten
from odyssean.snapshot.summary import COMPACT_LINES, Section, build_sections
from snapshot_helpers import WEEK, many, source_policy

GH = source_policy("greenhouse", attribution="Job data from public Greenhouse job boards")
SKILLS = [f"Skill {i:02d}" for i in range(12)]


def _data(rows: list[PostingRow]) -> SnapshotData:
    return build_snapshot_data(rows, SnapshotParams(week=WEEK))


def _section(data: SnapshotData, key: str, max_lines: int | None = None) -> Section:
    sections = build_sections(data) if max_lines is None else build_sections(data, max_lines)
    return next(s for s in sections if s.key == key)


def _skill_rows() -> list[PostingRow]:
    """Skill 11 is the most common and Skill 00 the least, the reverse of label order."""
    rows: list[PostingRow] = []
    for i, _ in enumerate(SKILLS):
        rows += many(20, skills=frozenset(SKILLS[i:]))
    return rows


def _pay_rows() -> list[PostingRow]:
    return (
        many(30, seniority="senior", work_model="remote", location="London", salary_gbp=90_000.0)
        + many(25, seniority="mid", work_model="hybrid", location="Rest of UK", salary_gbp=60_000.0)
        + many(7, seniority="junior", work_model="onsite", location="London", salary_gbp=35_000.0)
        + many(40, seniority="mid", work_model="hybrid", location="London")
    )


def _three_groups(junior: int) -> list[PostingRow]:
    return (
        many(30, seniority="senior", salary_gbp=90_000.0)
        + many(25, seniority="mid", salary_gbp=60_000.0)
        + many(junior, seniority="junior", salary_gbp=35_000.0)
    )


def test_skills_are_ranked_by_share_and_the_email_shows_ten() -> None:
    """AC-41a: the most asked-for skill comes first, and ten are listed."""
    lines = _section(_data(_skill_rows()), "skills").lines
    assert len(lines) == 10
    assert lines[0] == "Skill 11: 100% (n=240)"
    assert lines[1] == "Skill 10: 92% (n=220)"
    assert lines[-1].startswith("Skill 02:")


def test_the_compact_text_keeps_the_top_five() -> None:
    lines = _section(_data(_skill_rows()), "skills", COMPACT_LINES).lines
    assert [line.split(":")[0] for line in lines] == SKILLS[:6:-1]


def test_breakdown_lines_run_largest_first_with_suppressed_cells_last() -> None:
    """FR-38: a suppressed cell is still named, after the published ones, with no number."""
    rows = (
        many(30, role_family="ai_engineer")
        + many(90, role_family="ml_engineer")
        + many(60, role_family="data_scientist")
        + many(4, role_family="analyst")
    )
    lines = _section(_data(rows), "roles").lines
    assert lines[:2] == ("ML engineer: 49% (n=90)", "Data scientist: 33% (n=60)")
    assert lines[-2:] == ("AI engineer: suppressed", "analyst: suppressed")


def test_pay_is_aggregated_by_seniority_location_and_work_model() -> None:
    """FR-37, FR-38: one figure per group, and none for a group with fewer than 20 salaries."""
    data = _data(_pay_rows())
    seniority = {s.group: s for s in data.salary_seniority}
    assert seniority["senior"].median == 90_000.0
    assert seniority["senior"].n == 30
    assert seniority["junior"].suppressed
    assert seniority["junior"].median is None
    assert {s.group: s.median for s in data.salary_location} == {
        "London": 90_000.0,
        "Rest of UK": 60_000.0,
    }
    assert {s.group for s in data.salary_work_model} == {"hybrid", "onsite", "remote"}


def test_one_small_pay_group_takes_a_second_with_it() -> None:
    """FR-38: sample sizes add up to the total with pay, so one hidden group could be derived."""
    seniority = {s.group: s for s in _data(_three_groups(junior=7)).salary_seniority}
    assert seniority["junior"].suppressed
    assert seniority["mid"].suppressed  # the smallest published group goes with it
    assert seniority["mid"].median is None
    assert not seniority["senior"].suppressed


def test_two_small_pay_groups_need_no_complement() -> None:
    rows = _three_groups(junior=7) + many(5, seniority="intern", salary_gbp=25_000.0)
    seniority = {s.group: s for s in _data(rows).salary_seniority}
    assert seniority["junior"].suppressed
    assert seniority["intern"].suppressed
    assert seniority["mid"].median == 60_000.0


def test_pay_sections_list_the_group_with_most_salaries_first() -> None:
    data = _data(_pay_rows())
    lines = _section(data, "pay_seniority").lines
    assert lines[0].startswith("senior: median £90,000")
    assert lines[0].endswith("(n=30 with pay)")
    assert lines[1:] == ("junior: suppressed", "mid: suppressed")
    assert _section(data, "pay_location").title == "Pay by location"
    assert _section(data, "pay_work_model").lines[0].startswith("remote: median £90,000")


def test_the_pay_section_states_how_many_postings_give_a_salary() -> None:
    """AC-41a: the reader can see how thin the pay sample is."""
    data = _data(_pay_rows())
    lines = _section(data, "pay").lines
    assert lines[0].startswith("All roles: median £60,000")
    assert "Postings that state pay: 61% (n=62 of 102)" in lines
    assert any(line.startswith("Last 12 weeks, each role counted once: median") for line in lines)


def test_pay_by_role_is_its_own_section() -> None:
    rows = many(30, role_family="ml_engineer", salary_gbp=80_000.0)
    rows += many(40, role_family="data_scientist", salary_gbp=70_000.0)
    lines = _section(_data(rows), "pay_role").lines
    assert lines[0].startswith("Data scientist: median £70,000")
    assert lines[1].startswith("ML engineer: median £80,000")


def test_employers_with_the_most_open_roles_are_listed() -> None:
    """FR-38: only employers at or above the minimum, largest first; agencies are left out."""
    rows = (
        many(40, company_norm="acme", company_name="Acme Ltd")
        + many(70, company_norm="globex", company_name="Globex")
        + many(90, company_norm="hays", company_name="Hays", is_agency=True)
        + many(19, company_norm="tiny", company_name="Tiny Co")
    )
    lines = _section(_data(rows), "employers").lines
    assert lines == ("Globex: 70 open roles", "Acme Ltd: 40 open roles")


def test_linkedin_text_leaves_out_the_email_only_sections() -> None:
    """FR-41: the post stays short; the extra pay cuts and the employer list are email only."""
    rows = _pay_rows() + many(60, company_norm="globex", company_name="Globex")
    data = _data(rows)
    notes = build_notes(data, included=[GH], source_counts={"greenhouse": len(rows)})
    out = render_snapshot(data, notes, 6000)
    assert "Pay by seniority" in out.text
    assert "Employers with the most open roles" in out.text
    assert "Pay by seniority" in out.html
    assert "Pay by seniority" not in out.linkedin
    assert "Employers with the most open roles" not in out.linkedin


def test_the_new_pay_figures_are_stored_and_a_suppressed_one_keeps_no_value() -> None:
    """FR-38: the metric rows follow the same rule as the email."""
    stored = {
        (r.dimension, r.key): r for r in flatten(_data(_pay_rows())) if r.metric == "salary_median"
    }
    assert stored[("seniority", "senior")].value == 90_000.0
    assert stored[("location", "Rest of UK")].n == 25
    assert stored[("work_model", "onsite")].value is None
    assert stored[("work_model", "onsite")].n is None
