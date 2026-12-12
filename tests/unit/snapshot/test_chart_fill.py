"""Portrait charts fill the canvas whatever the category count (T64 polish, FR-41)."""

from __future__ import annotations

import pytest

from atalanta.snapshot.chart_style import PORTRAIT
from atalanta.snapshot.charts import build_charts
from atalanta.snapshot.models import Breakdown, SnapshotData
from snapshot_outputs_fixture import synthetic_data

# Header and footer take about a fifth of the canvas; the axes must cover >= 70% of the rest.
MIN_AXES_FRACTION = 0.70 * 0.80
FEW = 2


def _few_categories(data: SnapshotData) -> SnapshotData:
    def trim(breakdown: Breakdown) -> Breakdown:
        return breakdown.model_copy(update={"cells": breakdown.cells[:FEW]})

    return data.model_copy(
        update={
            "role_family": trim(data.role_family),
            "seniority": trim(data.seniority),
            "work_model": trim(data.work_model),
            "location": trim(data.location),
            "salary": data.salary[:FEW],
        }
    )


@pytest.mark.parametrize("trimmed", [False, True], ids=["full", "two-categories"])
def test_portrait_axes_fill_the_usable_height(trimmed: bool) -> None:
    """The plot area is at least ~70% of the usable height with any number of categories."""
    data, notes = synthetic_data()
    if trimmed:
        data = _few_categories(data)
    charts = [c for c in build_charts(data, notes) if c.size == PORTRAIT]
    assert charts
    for chart in charts:
        height = max(ax.get_position().height for ax in chart.figure.axes)
        assert height >= MIN_AXES_FRACTION, f"{chart.filename}: axes cover only {height:.2f}"
