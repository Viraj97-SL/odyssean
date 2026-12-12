"""FR-37, FR-38 (AC-37, AC-38): aggregates reconcile, suppress, and carry intervals and deltas."""

import pytest

from atalanta.snapshot.aggregates import build_snapshot_data
from atalanta.snapshot.models import Cell
from atalanta.snapshot.params import SnapshotParams
from atalanta.snapshot.suppression import MinCell
from snapshot_helpers import WEEK, many, posting_row

PARAMS = SnapshotParams(week=WEEK)


def _cells(data_cells: tuple[Cell, ...]) -> dict[str, Cell]:
    return {c.label: c for c in data_cells}


def test_breakdown_counts_reconcile_to_total() -> None:
    """AC-37: breakdown cells sum to the published total."""
    rows = many(60, role_family="ml_engineer") + many(40, role_family="data_scientist")
    data = build_snapshot_data(rows, PARAMS)
    cells = _cells(data.role_family.cells)
    assert data.n_postings == 100
    assert data.role_family.total == 100
    assert cells["ml_engineer"].n == 60
    assert cells["data_scientist"].n == 40
    assert cells["ml_engineer"].share == 0.6
    assert cells["ml_engineer"].share_interval is not None
    assert cells["ml_engineer"].share_interval.low < 0.6 < cells["ml_engineer"].share_interval.high


def test_small_cell_suppressed_with_complement() -> None:
    """AC-38: 19 postings suppressed, and a complementary cell hidden so it cannot be derived."""
    rows = many(19, role_family="mlops") + many(30, role_family="research")
    rows += many(200, role_family="ml_engineer")
    data = build_snapshot_data(rows, PARAMS)
    cells = _cells(data.role_family.cells)
    assert cells["mlops"].suppressed
    assert cells["mlops"].n is None
    assert cells["mlops"].share is None
    assert cells["research"].suppressed
    assert cells["research"].reason == "complementary"
    assert not cells["ml_engineer"].suppressed


def test_week_over_week_delta_in_percentage_points() -> None:
    rows = many(50, role_family="ml_engineer") + many(50, role_family="data_scientist")
    rows += many(30, role_family="ml_engineer", week_offset=1)
    rows += many(70, role_family="data_scientist", week_offset=1)
    data = build_snapshot_data(rows, PARAMS)
    cells = _cells(data.role_family.cells)
    assert cells["ml_engineer"].delta_share_pp == pytest.approx(20.0)  # 50% now, 30% before
    assert cells["data_scientist"].delta_share_pp == pytest.approx(-20.0)
    assert data.n_postings_prev_week == 100


def test_delta_absent_when_previous_week_is_too_small() -> None:
    rows = many(50) + many(5, week_offset=1)
    data = build_snapshot_data(rows, PARAMS)
    assert data.role_family.cells[0].delta_share_pp is None
    assert data.n_postings_prev_week is None


def test_location_split_london_versus_rest_of_uk() -> None:
    rows = many(40, location="London") + many(30, location="Rest of UK")
    rows += many(25, location="Outside UK or unknown")
    cells = _cells(build_snapshot_data(rows, PARAMS).location.cells)
    assert (cells["London"].n, cells["Rest of UK"].n) == (40, 30)


def test_skills_top_rising_and_cooling() -> None:
    this = many(100, skills=frozenset({"Python", "LangChain"}))[:60]
    this += many(40, skills=frozenset({"Python", "TensorFlow"}))
    prev = many(50, skills=frozenset({"Python", "LangChain"}), week_offset=1)
    prev += many(50, skills=frozenset({"Python", "TensorFlow"}), week_offset=1)
    data = build_snapshot_data(this + prev, PARAMS)
    top = _cells(data.top_skills.cells)
    assert top["Python"].share == 1.0
    assert data.top_skills.total is None  # skills overlap, so no total is published
    assert [m.label for m in data.rising_skills] == ["LangChain"]
    assert [m.label for m in data.cooling_skills] == ["TensorFlow"]
    assert data.rising_skills[0].delta_share_pp == pytest.approx(10.0)


def test_skill_movers_need_both_weeks_at_minimum() -> None:
    this = many(100, skills=frozenset({"Rust"}))
    prev = many(100, skills=frozenset({"Python"}), week_offset=1) + many(
        10, skills=frozenset({"Rust"}), week_offset=1
    )
    data = build_snapshot_data(this + prev, PARAMS)
    assert data.rising_skills == ()
    assert data.cooling_skills == ()


def test_salary_percentiles_and_suppression() -> None:
    rows = [
        posting_row(role_family="ml_engineer", salary_gbp=40_000 + i * 1_000) for i in range(30)
    ]
    rows += [posting_row(role_family="research", salary_gbp=90_000.0) for _ in range(5)]
    data = build_snapshot_data(rows, PARAMS)
    stats = {s.group: s for s in data.salary}
    assert stats["ml_engineer"].median == 54_500.0
    assert stats["ml_engineer"].median_interval is not None
    assert stats["research"].suppressed
    assert stats["research"].median is None
    assert stats["All roles"].n == 35


def test_sponsorship_shares_use_known_values_only() -> None:
    rows = many(30, licensed_sponsor=True) + many(30, licensed_sponsor=False)
    rows += many(40, licensed_sponsor=None)
    data = build_snapshot_data(rows, PARAMS)
    assert data.sponsorship_licensed.n_known == 60
    assert data.sponsorship_licensed.share == 0.5
    assert data.sponsorship_offered.suppressed


def test_top_companies_listed_only_at_or_above_threshold() -> None:
    """AC-39: a company with 12 postings is not listed; agencies are not listed at all."""
    rows = many(25, company_norm="bigco", company_name="BigCo")
    rows += many(12, company_norm="smallco", company_name="SmallCo")
    rows += many(30, company_norm="agency", company_name="Agency", is_agency=True)
    data = build_snapshot_data(rows, PARAMS)
    assert [(c.name, c.n) for c in data.top_companies] == [("BigCo", 25)]


def test_min_cell_override_is_carried() -> None:
    params = SnapshotParams(week=WEEK, min_cell=MinCell(5, override_used=True))
    data = build_snapshot_data(many(6), params)
    assert data.min_cell == 5
    assert data.min_cell_override is True
    assert data.n_postings == 6


def test_empty_week_has_no_figures() -> None:
    data = build_snapshot_data([], PARAMS)
    assert data.n_postings is None
    assert data.role_family.cells == ()
