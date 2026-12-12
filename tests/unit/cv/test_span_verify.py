"""FR-4 (AC-4), C22: spans verify against normalised text and map back to the extracted text."""

import unicodedata

from hypothesis import assume, given
from hypothesis import strategies as st

from atalanta.cv.offsets import NormalisedText, normalise, verify_span

EXTRACTED = "Built  ﬁne-tuned models\u00a0with machine\n   learning\tpipelines.\u200b"


def _span_of(norm: NormalisedText, quote: str) -> tuple[int, int]:
    start = norm.text.index(quote)
    return start, start + len(quote)


def test_ligature_and_whitespace_variants_pass() -> None:
    """A quote written with plain letters and single spaces verifies against ligature and
    multi-whitespace source text at the offsets in the normalised text."""
    norm = normalise(EXTRACTED)
    quote = "fine-tuned models with machine learning pipelines."
    start, end = _span_of(norm, quote)
    assert verify_span(norm, start, end, quote)
    assert verify_span(norm, start, end, "fine-tuned  models with machine\nlearning pipelines.")


def test_hallucinated_quote_fails() -> None:
    """FR-4: text that is not in the CV never verifies, even at plausible offsets."""
    norm = normalise(EXTRACTED)
    start, end = _span_of(norm, "machine learning")
    assert not verify_span(norm, start, end, "deep learning")


def test_wrong_offsets_fail_even_when_quote_exists() -> None:
    """The quote must sit at the claimed offsets, not merely somewhere in the text."""
    norm = normalise(EXTRACTED)
    start, end = _span_of(norm, "machine learning")
    assert not verify_span(norm, start + 1, end + 1, "machine learning")
    assert not verify_span(norm, 0, 5, "machine learning")


def test_out_of_range_and_empty_spans_fail() -> None:
    norm = normalise("short text")
    assert not verify_span(norm, -1, 3, "sho")
    assert not verify_span(norm, 0, 999, "short text")
    assert not verify_span(norm, 4, 4, "")
    assert not verify_span(norm, 5, 3, "x")


def test_normalisation_collapses_and_strips() -> None:
    norm = normalise("  a \t\n b\u200b\u00adc  ")
    assert norm.text == "a bc"


def test_span_maps_back_to_extracted_text() -> None:
    """C22: a normalised span maps to the original characters it came from."""
    norm = normalise(EXTRACTED)
    start, end = _span_of(norm, "fine-tuned")
    original_start, original_end = norm.to_original(start, end)
    assert EXTRACTED[original_start:original_end] == "ﬁne-tuned"


def test_combining_marks_stay_with_their_base() -> None:
    norm = normalise("Cafe\u0301 au lait")
    assert norm.text == unicodedata.normalize("NFKC", "Cafe\u0301 au lait")
    start, end = _span_of(norm, "Café")
    original_start, original_end = norm.to_original(start, end)
    assert "Cafe\u0301 au lait"[original_start:original_end] == "Cafe\u0301"


@given(st.text(max_size=200))
def test_offset_map_is_consistent(original: str) -> None:
    """Hypothesis: one map entry per output char, monotonic, within bounds."""
    norm = normalise(original)
    assert len(norm.starts) == len(norm.ends) == len(norm.text)
    for start, end in zip(norm.starts, norm.ends, strict=True):
        assert 0 <= start < end <= len(original)
    assert all(a <= b for a, b in zip(norm.starts, norm.starts[1:], strict=False))


@given(st.text(max_size=200))
def test_normalisation_is_idempotent(original: str) -> None:
    once = normalise(original).text
    assert normalise(once).text == once


@given(st.text(max_size=120), st.data())
def test_offset_round_trip(original: str, data: st.DataObject) -> None:
    """Hypothesis: every normalised substring is contained in the normalisation of the
    original slice it maps back to, and verifies at its own offsets."""
    norm = normalise(original)
    if not norm.text:
        return
    start = data.draw(st.integers(0, len(norm.text) - 1))
    end = data.draw(st.integers(start + 1, len(norm.text)))
    piece = norm.text[start:end]
    assume(piece.strip())
    assert verify_span(norm, start, end, piece)
    original_start, original_end = norm.to_original(start, end)
    assert piece.strip() in normalise(original[original_start:original_end]).text


def test_quote_with_leading_space_before_a_combining_mark_verifies() -> None:
    """Regression (found by hypothesis during C24): a space that carries a combining mark is an
    edge space too, so the quote and the slice compare equal after stripping."""
    norm = normalise("0000 \u0304")
    assert verify_span(norm, 4, 6, " \u0304")
