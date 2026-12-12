"""FR-41 (AC-41): chart PNGs, email and LinkedIn text for a built snapshot."""

from __future__ import annotations

import html
import struct

import pytest

from atalanta.snapshot.attribution import BRAND_LINE, SnapshotNotes
from atalanta.snapshot.charts import LANDSCAPE, PORTRAIT, build_charts, render_png
from atalanta.snapshot.models import SnapshotData
from atalanta.snapshot.render import (
    LinkedInTooLongError,
    RenderedSnapshot,
    build_email,
    render_snapshot,
)
from atalanta.snapshot.validate import check_pii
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


def _rendered(limit: int = 3000) -> tuple[SnapshotData, SnapshotNotes, RenderedSnapshot]:
    data, notes = synthetic_data()
    return data, notes, render_snapshot(data, notes, limit)


def test_email_and_linkedin_text() -> None:
    """AC-41: HTML and text bodies and a LinkedIn text under the limit, all carrying the notes."""
    _data, notes, out = _rendered()
    assert out.subject == "Westwatch: UK AI/ML Jobs Weekly, 2026-W50"
    assert notes.noncommercial_statement is not None
    for body in (html.unescape(out.html), out.text, out.linkedin):
        assert notes.methodology.text in body
        assert notes.noncommercial_statement in body
        assert notes.footer() in body
        assert BRAND_LINE in body
    assert "Odyssean" in out.html
    assert "ML engineer" in out.text
    assert "within sampling noise" in out.text
    assert len(out.linkedin) <= 3000


def test_html_is_autoescaped() -> None:
    """T-16: a hostile company or source name cannot inject markup."""
    data, notes = synthetic_data()
    evil = data.sources[0].model_copy(update={"display_name": "<script>alert(1)</script>"})
    out = render_snapshot(
        data.model_copy(update={"sources": (evil, *data.sources[1:])}), notes, 3000
    )
    assert "<script>" not in out.html
    assert "&lt;script&gt;" in out.html
    assert "<script>" in out.text  # plain text is not HTML


def test_linkedin_drops_optional_sections_to_fit() -> None:
    data, notes, full = _rendered()
    short = render_snapshot(data, notes, len(full.linkedin) - 300).linkedin
    assert len(short) <= len(full.linkedin) - 300
    assert notes.methodology.text in short
    assert "Pay" in short  # highest priority section survives


def test_linkedin_fails_rather_than_truncate_fixed_parts() -> None:
    data, notes, _ = _rendered()
    with pytest.raises(LinkedInTooLongError):
        render_snapshot(data, notes, 500)


def test_suppressed_values_are_words_not_numbers() -> None:
    rows = (
        many(150, role_family="ml_engineer")
        + many(100, role_family="ai_engineer")
        + many(5, role_family="data_scientist")
    )
    data, notes = synthetic_data(rows)
    assert "Data scientist: suppressed" in render_snapshot(data, notes, 3000).text


def test_outgoing_email_carries_png_attachments() -> None:
    """AC-41: the result is a valid `OutgoingEmail` for T67."""
    data, notes, out = _rendered()
    charts = [c for c in build_charts(data, notes) if c.size == PORTRAIT][:2]
    pngs = {c.filename: render_png(c.figure) for c in charts}
    email = build_email(out, pngs, ["reader@example.org"])
    assert [a.filename for a in email.attachments] == sorted(pngs)
    assert email.recipients == ["reader@example.org"]


def test_rendered_pii_scan() -> None:
    """T-16: the gate fails when rendered text carries an email address."""
    data, notes, out = _rendered()
    clean = {"email.txt": out.text, "email.html": out.html, "linkedin.txt": out.linkedin}
    assert check_pii(clean) == []
    leaky = render_snapshot(
        data.model_copy(
            update={
                "sources": (data.sources[0].model_copy(update={"display_name": "jo@example.org"}),)
            }
        ),
        notes,
        3000,
    )
    failures = check_pii({"email.txt": leaky.text})
    assert [f.check for f in failures] == ["pii"]
