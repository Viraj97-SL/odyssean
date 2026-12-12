"""R-04 (FR-37): trends use a fixed-source-weight index and Mann-Kendall over enough weeks."""

from atalanta.snapshot.aggregates import build_snapshot_data
from atalanta.snapshot.params import SnapshotParams
from atalanta.snapshot.rows import PostingRow
from atalanta.snapshot.trends import build_trends
from snapshot_helpers import WEEK, many


def _volume_rows(weeks: int, per_week: int) -> list[PostingRow]:
    rows = []
    for offset in range(weeks):
        n = per_week + (weeks - offset) * 5  # growing towards the current week
        rows += many(n, source="a", week_offset=offset)
        rows += many(n, source="b", week_offset=offset)
    return rows


def test_no_trend_below_six_weeks() -> None:
    trends = build_trends(_volume_rows(5, 30), week=WEEK, trend_weeks=5, min_cell=20)
    volume = next(t for t in trends if t.metric == "volume")
    assert volume.trend is None
    assert volume.alert is False


def test_rising_volume_alerts_when_two_sources_agree() -> None:
    trends = build_trends(_volume_rows(8, 30), week=WEEK, trend_weeks=8, min_cell=20)
    volume = next(t for t in trends if t.metric == "volume")
    assert volume.trend is not None
    assert volume.trend.direction == "rising"
    assert volume.sources_agreeing == 2
    assert volume.alert is True
    assert volume.weeks[-1] == WEEK
    assert len(volume.weeks) == 8


def test_single_source_trend_does_not_alert() -> None:
    rows = []
    for offset in range(8):
        rows += many(30 + (8 - offset) * 5, source="a", week_offset=offset)
    volume = next(
        t for t in build_trends(rows, week=WEEK, trend_weeks=8, min_cell=20) if t.metric == "volume"
    )
    assert volume.trend is not None
    assert volume.trend.significant
    assert volume.sources_agreeing == 1
    assert volume.alert is False


def test_fixed_weight_index_ignores_source_mix_shift() -> None:
    """R-04 D: per-source share constant, mix shifting to source b: raw drifts, fixed is flat."""
    rows = []
    for step, offset in enumerate(range(7, -1, -1)):  # oldest first
        a_n, b_n = 100 - step * 8, 40 + step * 8
        rows += many(a_n // 10, source="a", role_family="mlops", week_offset=offset)
        rows += many(a_n - a_n // 10, source="a", role_family="ml_engineer", week_offset=offset)
        rows += many(b_n // 2, source="b", role_family="mlops", week_offset=offset)
        rows += many(b_n - b_n // 2, source="b", role_family="ml_engineer", week_offset=offset)
    trends = build_trends(rows, week=WEEK, trend_weeks=8, min_cell=20)
    mlops = next(t for t in trends if t.metric == "role_family_share:mlops")
    assert mlops.trend is not None
    assert mlops.trend.direction == "rising"
    fixed = [v for v in mlops.fixed_weight_values if v is not None]
    assert max(fixed) - min(fixed) < 0.03


def test_trends_attached_to_snapshot_data() -> None:
    data = build_snapshot_data(_volume_rows(8, 30), SnapshotParams(week=WEEK, trend_weeks=8))
    assert any(t.metric == "volume" for t in data.trends)


def test_weeks_below_minimum_are_not_published() -> None:
    rows = many(10, week_offset=0) + many(40, week_offset=1)
    volume = next(
        t for t in build_trends(rows, week=WEEK, trend_weeks=2, min_cell=20) if t.metric == "volume"
    )
    assert volume.values == (40.0, None)
