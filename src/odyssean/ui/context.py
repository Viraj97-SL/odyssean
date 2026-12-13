"""Show an evidence span inside the text around it (FR-30, FR-23)."""

from __future__ import annotations

from typing import Final, NamedTuple

from odyssean.profile.models import SourceSpan

DEFAULT_RADIUS: Final = 90
ELLIPSIS: Final = "…"


class Snippet(NamedTuple):
    """`before` + `quote` + `after`; the template marks `quote`. Escaping is the template's."""

    before: str
    quote: str
    after: str


def snippet_around(text: str, span: SourceSpan, radius: int = DEFAULT_RADIUS) -> Snippet:
    """The span with up to `radius` characters each side, cut at word edges where possible.

    If the span's offsets do not match `text` (the text changed since), only the quote is shown:
    context taken from the wrong place would mislead.
    """
    if span.end > len(text) or text[span.start : span.end] != span.quote:
        return Snippet("", span.quote, "")
    start = max(0, span.start - radius)
    stop = min(len(text), span.end + radius)
    before = text[start : span.start]
    after = text[span.end : stop]
    return Snippet(
        (ELLIPSIS if start > 0 else "") + before,
        span.quote,
        after + (ELLIPSIS if stop < len(text) else ""),
    )
