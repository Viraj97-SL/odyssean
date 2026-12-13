"""FR-38 (AC-38): small-cell suppression, complementary suppression, minimum-sample statistics."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from odyssean.snapshot.suppression import (
    DEFAULT_MIN_CELL,
    SUPPRESSED,
    MinCellError,
    resolve_min_cell,
    suppress_breakdown,
    suppress_stat,
)


def test_cell_of_19_suppressed_and_20_shown() -> None:
    """AC-38: 19 postings is suppressed, 20 shows its value (total unpublished, so no pairing)."""
    result = suppress_breakdown(
        {"small": 19, "exact": 20, "big": 500}, min_cell=DEFAULT_MIN_CELL, total_published=False
    )
    by_label = {cell.label: cell for cell in result.cells}
    assert by_label["small"].suppressed is True
    assert by_label["small"].n is None
    assert by_label["small"].display == SUPPRESSED
    assert by_label["exact"].suppressed is False
    assert by_label["exact"].n == 20
    assert by_label["exact"].display == "20"


def test_complementary_suppression_hides_second_cell() -> None:
    """AC-38: with a visible total and one suppressed cell, a second cell is hidden too."""
    result = suppress_breakdown({"tiny": 3, "mid": 40, "big": 900})
    by_label = {cell.label: cell for cell in result.cells}
    assert by_label["tiny"].reason == "small"
    assert by_label["mid"].reason == "complementary"  # smallest visible cell
    assert by_label["big"].suppressed is False
    assert result.total == 943
    assert result.total_suppressed is False


def test_no_complementary_when_nothing_suppressed_or_total_hidden() -> None:
    clean = suppress_breakdown({"a": 30, "b": 40})
    assert not any(cell.suppressed for cell in clean.cells)
    unpublished = suppress_breakdown({"tiny": 3, "big": 900}, total_published=False)
    assert {c.label: c.suppressed for c in unpublished.cells} == {"big": False, "tiny": True}
    assert unpublished.total is None


def test_single_cell_breakdown_hides_total_too() -> None:
    """A lone small cell would equal the total, so the total is suppressed as well."""
    result = suppress_breakdown({"only": 7})
    assert result.cells[0].suppressed is True
    assert result.total_suppressed is True
    assert result.total is None


def test_total_below_minimum_suppresses_everything() -> None:
    result = suppress_breakdown({"a": 5, "b": 6})
    assert all(cell.suppressed for cell in result.cells)
    assert result.total_suppressed is True


def test_complementary_tie_break_is_deterministic() -> None:
    first = suppress_breakdown({"x": 1, "b": 50, "a": 50, "z": 900})
    second = suppress_breakdown({"z": 900, "a": 50, "b": 50, "x": 1})
    assert {c.label for c in first.cells if c.reason == "complementary"} == {"a"}
    assert {c.label for c in second.cells if c.reason == "complementary"} == {"a"}


def test_min_cell_override_rejected_without_flag() -> None:
    """AC-38: `--min-cell 5` is rejected without the override flag."""
    with pytest.raises(MinCellError, match="override"):
        resolve_min_cell(5)
    decision = resolve_min_cell(5, override=True)
    assert decision.value == 5
    assert decision.override_used is True


def test_min_cell_at_or_above_floor_needs_no_override() -> None:
    assert resolve_min_cell(None).value == DEFAULT_MIN_CELL
    higher = resolve_min_cell(50)
    assert (higher.value, higher.override_used) == (50, False)
    # An unnecessary override flag is not recorded as used.
    assert resolve_min_cell(25, override=True).override_used is False


@pytest.mark.parametrize("bad", [0, -3])
def test_min_cell_must_be_positive_even_with_override(bad: int) -> None:
    with pytest.raises(MinCellError):
        resolve_min_cell(bad, override=True)


def test_statistics_hidden_below_minimum_sample() -> None:
    """FR-38: medians and percentiles are not shown below the minimum sample."""
    assert suppress_stat(52000.0, n=19) == SUPPRESSED
    assert suppress_stat(52000.0, n=20) == 52000.0
    assert suppress_stat(None, n=500) is None


def test_manifest_records_threshold_and_override() -> None:
    result = suppress_breakdown(
        {"tiny": 3, "mid": 40, "big": 900}, min_cell=resolve_min_cell(10, override=True)
    )
    manifest = result.manifest()
    assert manifest == {
        "min_cell": 10,
        "min_cell_override": True,
        "primary_suppressed": 1,
        "complementary_suppressed": 1,
        "total_suppressed": False,
    }


counts_strategy = st.dictionaries(
    st.text(alphabet="abcdefghij", min_size=1, max_size=3),
    st.integers(min_value=0, max_value=200),
    min_size=1,
    max_size=8,
)


@given(counts=counts_strategy)
def test_property_suppressed_cell_cannot_be_derived(counts: dict[str, int]) -> None:
    """AC-38 (hypothesis): small cells are hidden, visible cells are real, and a lone hidden
    cell is never recoverable from the published total."""
    result = suppress_breakdown(counts)
    suppressed = [cell for cell in result.cells if cell.suppressed]
    for cell in result.cells:
        if counts[cell.label] < DEFAULT_MIN_CELL:
            assert cell.suppressed
        if not cell.suppressed:
            assert cell.n == counts[cell.label]
            assert counts[cell.label] >= DEFAULT_MIN_CELL
        else:
            assert cell.n is None
    if result.total is not None:
        assert result.total == sum(counts.values())
        assert len(suppressed) != 1
    if len(suppressed) == 1:
        assert result.total_suppressed


@given(counts=counts_strategy)
def test_property_suppression_is_order_independent(counts: dict[str, int]) -> None:
    forward = suppress_breakdown(counts)
    backward = suppress_breakdown(dict(reversed(list(counts.items()))))
    assert {c.label: c.suppressed for c in forward.cells} == {
        c.label: c.suppressed for c in backward.cells
    }
