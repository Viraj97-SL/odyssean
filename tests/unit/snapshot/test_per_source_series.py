"""FR-44 (AC-44): per-source figures and series next to the combined ones, with the source mix."""

import pytest

from odyssean.snapshot.aggregates import build_snapshot_data
from odyssean.snapshot.params import SnapshotParams
from odyssean.snapshot.rows import PostingRow
from snapshot_helpers import WEEK, many, posting_row

PARAMS = SnapshotParams(week=WEEK, source_names={"greenhouse": "Greenhouse", "adzuna": "Adzuna"})


def _rows() -> list[PostingRow]:
    rows = [posting_row(source="greenhouse", salary_gbp=80_000.0) for _ in range(40)]
    rows += [posting_row(source="adzuna", salary_gbp=50_000.0) for _ in range(60)]
    return rows


def test_each_source_shows_its_figure_n_and_the_combined_with_mix() -> None:
    """AC-44: different medians per source, each with n, next to the combined figure."""
    data = build_snapshot_data(_rows(), PARAMS)
    by_source = {s.source_id: s for s in data.sources}
    assert by_source["greenhouse"].salary.median == 80_000.0
    assert by_source["greenhouse"].salary.n == 40
    assert by_source["adzuna"].salary.median == 50_000.0
    assert by_source["adzuna"].n == 60
    assert by_source["adzuna"].display_name == "Adzuna"
    assert by_source["greenhouse"].mix_share == pytest.approx(0.4)
    assert by_source["adzuna"].mix_share == pytest.approx(0.6)
    combined = next(s for s in data.salary if s.group == "All roles")
    assert combined.median == 50_000.0  # follows the dominant source: why the split matters
    assert combined.n == 100


def test_small_source_is_suppressed_with_its_salary() -> None:
    rows = many(60, source="greenhouse") + many(5, source="lever", salary_gbp=1.0)
    data = build_snapshot_data(rows, PARAMS)
    lever = next(s for s in data.sources if s.source_id == "lever")
    assert lever.suppressed is True
    assert lever.n is None
    assert lever.mix_share is None
    assert lever.salary.suppressed is True
    assert lever.display_name == "lever"  # falls back to the id when no name is given


def test_weekly_series_per_source_and_combined() -> None:
    rows = []
    for offset in range(3):
        rows += many(30 + offset * 10, source="greenhouse", week_offset=offset)
        rows += many(25, source="adzuna", week_offset=offset)
    data = build_snapshot_data(rows, SnapshotParams(week=WEEK, trend_weeks=3))
    series = {s.source_id: s.points for s in data.source_series}
    assert [p.n for p in series["greenhouse"]] == [50, 40, 30]  # oldest first
    assert series["greenhouse"][-1].week == WEEK
    assert [p.n for p in data.combined_series] == [75, 65, 55]


def test_series_points_below_minimum_are_not_published() -> None:
    rows = many(30, source="greenhouse") + many(8, source="greenhouse", week_offset=1)
    data = build_snapshot_data(rows, SnapshotParams(week=WEEK, trend_weeks=2))
    points = {s.source_id: s.points for s in data.source_series}["greenhouse"]
    assert [p.n for p in points] == [None, 30]


def test_empty_input_has_no_sources() -> None:
    data = build_snapshot_data([], PARAMS)
    assert data.sources == ()
    assert data.source_series == ()
