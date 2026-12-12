"""FR-39 (AC-39): attribution, non-commercial statement and methodology note."""

from datetime import date
from typing import Any

from atalanta.snapshot.aggregates import build_snapshot_data
from atalanta.snapshot.attribution import build_notes
from atalanta.snapshot.models import SnapshotData
from atalanta.snapshot.params import SnapshotParams
from atalanta.snapshot.rows import PostingRow
from atalanta.snapshot.suppression import MinCell
from snapshot_helpers import WEEK, many, source_policy

GH = source_policy("greenhouse", attribution="Job data from public Greenhouse job boards")
SPONSOR = source_policy(
    "sponsor_register", attribution="UK Register of Licensed Sponsors, Home Office"
)
ADZUNA = source_policy(
    "adzuna", "aggregate_noncommercial", attribution="Jobs data provided by Adzuna"
)


def _data(rows: list[PostingRow] | None = None, **params: Any) -> SnapshotData:
    rows = rows if rows is not None else many(60, licensed_sponsor=True) + many(40)
    return build_snapshot_data(rows, SnapshotParams(week=WEEK, **params))


def test_attribution_strings_of_sources_and_sponsor_register_are_present() -> None:
    """AC-39: Greenhouse and the sponsor register both appear."""
    notes = build_notes(
        _data(), included=[GH], source_counts={"greenhouse": 100}, reference=[SPONSOR]
    )
    assert "Job data from public Greenhouse job boards" in notes.attributions
    assert "UK Register of Licensed Sponsors, Home Office" in notes.attributions
    assert notes.noncommercial_statement is None


def test_sponsor_register_not_cited_when_sponsorship_is_suppressed() -> None:
    data = _data(many(100))  # no sponsor flag known on any posting
    notes = build_notes(data, included=[GH], source_counts={"greenhouse": 100}, reference=[SPONSOR])
    assert notes.attributions == ("Job data from public Greenhouse job boards",)


def test_noncommercial_statement_when_noncommercial_source_included() -> None:
    notes = build_notes(
        _data(), included=[GH, ADZUNA], source_counts={"greenhouse": 60, "adzuna": 40}
    )
    assert notes.noncommercial_statement is not None
    assert "non-commercial" in notes.noncommercial_statement
    assert "Adzuna" in notes.noncommercial_statement
    assert "Greenhouse" not in notes.noncommercial_statement


def test_methodology_states_source_mix_range_dedup_and_suppression() -> None:
    notes = build_notes(
        _data(), included=[GH, ADZUNA], source_counts={"greenhouse": 60, "adzuna": 40}
    )
    text = notes.methodology.text
    assert "Greenhouse 60%" in text
    assert "Adzuna 40%" in text
    assert "07 Dec to 13 Dec 2026" in text
    assert "2026-W50" in text
    assert "duplicate" in text.lower()
    assert "20" in text
    assert "suppressed" in text
    assert notes.methodology.date_range == (date(2026, 12, 7), date(2026, 12, 13))


def test_small_source_in_mix_is_suppressed_with_complement() -> None:
    other = source_policy("lever", attribution="Job data from public Lever job boards")
    counts = {"greenhouse": 70, "lever": 5, "adzuna": 25}
    notes = build_notes(_data(), included=[GH, other, ADZUNA], source_counts=counts)
    mix = {e.source_id: e for e in notes.methodology.source_mix}
    assert mix["lever"].suppressed is True
    assert mix["lever"].share is None
    assert mix["adzuna"].suppressed is True  # complementary: the share of lever cannot be derived
    assert mix["greenhouse"].share == 0.7
    assert "Lever (suppressed)" in notes.methodology.text
    assert "Lever 5" not in notes.methodology.text


def test_override_threshold_is_disclosed() -> None:
    data = _data(min_cell=MinCell(5, override_used=True))
    notes = build_notes(data, included=[GH], source_counts={"greenhouse": 100})
    assert "lowered to 5" in notes.methodology.text


def test_footer_joins_attributions() -> None:
    notes = build_notes(
        _data(), included=[GH, ADZUNA], source_counts={"greenhouse": 60, "adzuna": 40}
    )
    assert notes.footer().startswith("Sources: ")
    assert "Jobs data provided by Adzuna" in notes.footer()
