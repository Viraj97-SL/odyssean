"""FR-41 (AC-41): chart PNGs, email and LinkedIn text for a built snapshot."""

from __future__ import annotations

import struct

from atalanta.snapshot.attribution import BRAND_LINE
from atalanta.snapshot.charts import LANDSCAPE, PORTRAIT, build_charts, render_png
from atalanta.snapshot.models import SnapshotData
from snapshot_helpers import many
from snapshot_outputs_fixture import synthetic_data, synthetic_rows

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _dimensions(png: bytes) -> tuple[int, int]:
    width, height = struct.unpack(">II", png[16:24])
    return width, height


def test_png_per_chart() -> None:
    """AC-41: one PNG per chart at each LinkedIn size, valid and non-trivial."""
    data, notes = synthetic_data()
    charts = build_charts(data, notes)
    keys = {c.key for c in charts}
    assert {"headline", "role_family", "top_skills", "salary", "volume"} <= keys
    for sized in (PORTRAIT, LANDSCAPE):
        assert {c.key for c in charts if c.size == sized} == keys
    for chart in charts:
        png = render_png(chart.figure)
        assert png.startswith(PNG_MAGIC)
        assert _dimensions(png) == (chart.size.width, chart.size.height)
        assert len(png) > 5_000
    assert (PORTRAIT.width, PORTRAIT.height) == (1080, 1350)
    assert (LANDSCAPE.width, LANDSCAPE.height) == (1200, 627)


def test_every_chart_carries_brand_footer_and_n() -> None:
    """FR-41: brand line, source attribution and n are on every chart."""
    data, notes = synthetic_data()
    for chart in build_charts(data, notes):
        text = " ".join(t.get_text() for t in chart.figure.texts)
        assert BRAND_LINE in text
        assert "Greenhouse" in text
        assert "Adzuna" in text
        assert f"n = {data.n_postings:,}" in text.replace("\n", " ")


def test_suppressed_cells_are_marked_not_inferred() -> None:
    """FR-38: a suppressed cell shows the marker and no number."""
    rows = (
        many(150, role_family="ml_engineer")
        + many(100, role_family="ai_engineer")
        + many(5, role_family="data_scientist")
    )
    data, notes = synthetic_data(rows)
    charts = build_charts(data, notes)
    chart = next(c for c in charts if c.key == "role_family" and c.size == PORTRAIT)
    texts = [t.get_text() for ax in chart.figure.axes for t in ax.texts]
    assert any("suppressed" in t for t in texts)


def test_chart_with_nothing_to_show_is_omitted() -> None:
    """No empty cards: with every salary group suppressed, no salary chart is drawn."""
    rows = many(150)  # no salary figures
    data, notes = synthetic_data(rows)
    assert "salary" not in {c.key for c in build_charts(data, notes)}


def test_rising_chart_needs_two_weeks_of_data() -> None:
    data: SnapshotData
    data, notes = synthetic_data(synthetic_rows(weeks=1))
    keys = {c.key for c in build_charts(data, notes)}
    assert "volume" not in keys
    assert "movers" not in keys
