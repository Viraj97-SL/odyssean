"""FR-42 (AC-42): the validation gate stops a bad snapshot and names the failing check."""

from __future__ import annotations

import pytest
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from odyssean.snapshot.chart_style import LANDSCAPE
from odyssean.snapshot.charts import Chart, build_charts
from odyssean.snapshot.models import Interval, SalaryStat, SnapshotData
from odyssean.snapshot.validate import (
    ValidationFailedError,
    check_charts,
    check_finite,
    check_salary_consistency,
    require_valid,
)
from snapshot_outputs_fixture import synthetic_data


def _chart(figure: Figure) -> Chart:
    FigureCanvasAgg(figure)
    return Chart(key="x", size=LANDSCAPE, figure=figure)


def _with_salary(data: SnapshotData, weekly: float, rolling: float) -> SnapshotData:
    def stat(median: float) -> SalaryStat:
        return SalaryStat(
            group="All roles",
            n=100,
            suppressed=False,
            p25=median,
            median=median,
            p75=median,
            median_interval=Interval(low=median, high=median),
        )

    return data.model_copy(update={"salary": (stat(weekly),), "salary_rolling": stat(rolling)})


def test_real_charts_pass_the_gate() -> None:
    """The charts we ship have no overlapping labels and no empty axes."""
    data, notes = synthetic_data()
    assert check_charts(build_charts(data, notes)) == []


def test_nan_and_inf_in_chart_input_are_named() -> None:
    """AC-42: NaN anywhere in the aggregates fails the `finite` check."""
    data, _ = synthetic_data()
    stat = data.salary[0].model_copy(update={"median": float("nan"), "p75": float("inf")})
    bad = data.model_copy(update={"salary": (stat,)})
    failures = check_finite(bad)
    assert [f.check for f in failures] == ["finite"]
    assert "salary" in failures[0].detail


def test_clean_data_is_finite() -> None:
    data, _ = synthetic_data()
    assert check_finite(data) == []


def test_overlapping_labels_are_a_collision() -> None:
    fig = Figure(figsize=(4, 3), dpi=100)
    ax = fig.add_axes((0.1, 0.1, 0.8, 0.8))
    ax.text(0.5, 0.5, "Alpha label")
    ax.text(0.5, 0.5, "Beta label")
    assert [f.check for f in check_charts([_chart(fig)])] == ["label_collision"]


def test_axes_without_content_are_an_empty_card() -> None:
    fig = Figure(figsize=(4, 3), dpi=100)
    fig.add_axes((0.1, 0.1, 0.8, 0.8))
    assert [f.check for f in check_charts([_chart(fig)])] == ["empty_card"]


def test_salary_weekly_vs_rolling_divergence_is_flagged() -> None:
    """AC-42: weekly median 40% away from the rolling median, threshold 25%."""
    data, _ = synthetic_data()
    failures = check_salary_consistency(_with_salary(data, 70_000, 50_000), threshold=0.25)
    assert [f.check for f in failures] == ["salary_divergence"]
    assert "70,000" in failures[0].detail
    assert check_salary_consistency(_with_salary(data, 55_000, 50_000), threshold=0.25) == []


def test_missing_salary_figure_is_not_a_divergence() -> None:
    data, _ = synthetic_data()
    assert check_salary_consistency(data.model_copy(update={"salary_rolling": None}), 0.25) == []


def test_require_valid_raises_naming_every_failing_check() -> None:
    """AC-42: non-zero exit (3) and the failing check names in the message."""
    data, notes = synthetic_data()
    bad = _with_salary(data, 70_000, 50_000)
    with pytest.raises(ValidationFailedError) as caught:
        require_valid(bad, build_charts(data, notes), {"email.txt": "write to a@b.co"}, 0.25)
    assert caught.value.exit_code == 3
    names = {f.check for f in caught.value.failures}
    assert names == {"salary_divergence", "pii"}
    assert "salary_divergence" in str(caught.value)


def test_require_valid_passes_clean_output() -> None:
    data, notes = synthetic_data()
    require_valid(data, build_charts(data, notes), {"email.txt": "No personal data."}, 0.25)
