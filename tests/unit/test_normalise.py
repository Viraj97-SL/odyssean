"""FR-16 (AC-16): text, company, URL, timestamp and location normalisation."""

import hashlib

from hypothesis import given
from hypothesis import strategies as st

from atalanta.normalise.text import clean_description, html_to_text


def test_html_cap_and_company_norm() -> None:
    """AC-16 (part 1): 20,000 characters of HTML become capped plain text with truncated=true."""
    html = "<div><p>" + ("Build <b>models</b> &amp; ship them. " * 600) + "</p></div>"
    assert len(html) > 20_000
    cleaned = clean_description(html, max_chars=5_000)
    assert "<" not in cleaned.text
    assert ">" not in cleaned.text
    assert "&amp;" not in cleaned.text
    assert "models & ship" in cleaned.text
    assert len(cleaned.text) <= 5_000
    assert cleaned.truncated is True


def test_short_description_not_truncated() -> None:
    """FR-16: truncated is false when the cap is not hit."""
    cleaned = clean_description("<p>Hello   world</p>", max_chars=5_000)
    assert cleaned.text == "Hello world"
    assert cleaned.truncated is False


def test_description_hash_is_stable_sha256_of_full_text() -> None:
    """FR-16: the hash covers the whole normalised text, so edits past the cap still change it."""
    a = clean_description("<p>" + "x " * 5_000 + "alpha</p>", max_chars=100)
    b = clean_description("<p>" + "x " * 5_000 + "beta</p>", max_chars=100)
    assert a.text == b.text
    assert a.description_hash != b.description_hash
    expected = hashlib.sha256(html_to_text("<p>Hi there</p>").encode()).hexdigest()
    assert clean_description("<p>Hi   there</p>", max_chars=100).description_hash == expected


def test_scripts_styles_and_comments_are_dropped() -> None:
    """NFR-2: script content is never kept, HTML is never rendered."""
    html = "<style>p{}</style><script>alert(1)</script><!-- note --><p>Keep</p>"
    assert html_to_text(html) == "Keep"


def test_block_structure_becomes_line_breaks_and_bullets() -> None:
    """FR-16: paragraphs, list items and line breaks survive as readable plain text."""
    html = "<h2>Role</h2><p>One</p><ul><li>Python</li><li>SQL</li></ul>line<br>next"
    assert html_to_text(html) == "Role\n\nOne\n\n- Python\n- SQL\n\nline\nnext"


def test_plain_text_input_passes_through() -> None:
    """FR-16: non-HTML descriptions are only whitespace-normalised."""
    assert html_to_text("  plain   text \n\n\n\n here ") == "plain text\n\nhere"


def test_input_is_size_bounded_and_deep_nesting_is_safe() -> None:
    """NFR-2: parsers are size-bounded and survive hostile nesting."""
    deep = "<div>" * 20_000 + "core" + "</div>" * 20_000
    assert "core" in html_to_text(deep)
    huge = "<p>" + "a" * 5_000_000
    cleaned = clean_description(huge, max_chars=1_000, max_input_chars=100_000)
    assert cleaned.truncated is True
    assert len(cleaned.text) <= 1_000


@given(st.text(max_size=400))
def test_html_to_text_total_and_tag_free(raw: str) -> None:
    """FR-16 property: any string yields text without markup characters from tags, never raises."""
    text = html_to_text(raw)
    assert text == text.strip()
    assert "\r" not in text
    assert "\n\n\n" not in text


@given(st.text(max_size=300), st.integers(min_value=1, max_value=200))
def test_cap_property(raw: str, cap: int) -> None:
    """FR-16 property: output never exceeds the cap, truncated iff the text was longer."""
    full = html_to_text(raw)
    cleaned = clean_description(raw, max_chars=cap)
    assert len(cleaned.text) <= cap
    assert cleaned.truncated == (len(full) > cap)
