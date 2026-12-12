"""Description cleaning (FR-16): HTML to plain text, whitespace normalisation, length cap, hash.

Postings are untrusted (NFR-2): HTML is never rendered, scripts and styles are dropped, and the
input is cut to a fixed size before it reaches the parser. The stdlib event parser is used
rather than a tree builder because tree edits are quadratic on deeply nested input (measured:
BeautifulSoup `insert_after` took 11 s at 10,000 nested tags).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Final

DEFAULT_MAX_INPUT_CHARS: Final = 2_000_000
_DROPPED_TAGS: Final = frozenset({"script", "style", "noscript", "template", "iframe", "object"})
_BLOCK_TAGS: Final = frozenset(
    {"p", "div", "section", "article", "header", "footer", "main", "aside", "nav"}
    | {"blockquote", "pre", "table", "ul", "ol", "dl", "hr", "form", "fieldset"}
    | {"h1", "h2", "h3", "h4", "h5", "h6"}
)
_LINE_TAGS: Final = frozenset({"br", "tr", "dt", "dd"})


@dataclass(frozen=True)
class CleanedDescription:
    """Capped plain text, whether anything was cut, and a hash of the full normalised text."""

    text: str
    truncated: bool
    description_hash: str


class _TextExtractor(HTMLParser):
    """Collects visible text, turning block structure into line breaks and list bullets."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0
        self._skip_tag = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip_depth:
            self._skip_depth += tag == self._skip_tag
        elif tag in _DROPPED_TAGS:
            self._skip_tag, self._skip_depth = tag, 1
        else:
            self.parts.append(self._separator(tag, opening=True))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if not self._skip_depth:
            self.parts.append(self._separator(tag, opening=True))

    def handle_endtag(self, tag: str) -> None:
        if self._skip_depth:
            self._skip_depth -= tag == self._skip_tag
        else:
            self.parts.append(self._separator(tag, opening=False))

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)

    @staticmethod
    def _separator(tag: str, *, opening: bool) -> str:
        if tag in _BLOCK_TAGS:
            return "\n\n"
        if tag in _LINE_TAGS:
            return "\n" if opening or tag != "br" else ""
        if tag == "li":
            return "\n- " if opening else ""
        return ""


def _normalise_whitespace(text: str) -> str:
    lines: list[str] = []
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if line or (lines and lines[-1]):
            lines.append(line)
    return "\n".join(lines).strip()


def html_to_text(markup: str, *, max_input_chars: int = DEFAULT_MAX_INPUT_CHARS) -> str:
    """Convert HTML (or plain text) to whitespace-normalised plain text."""
    extractor = _TextExtractor()
    extractor.feed(markup[:max_input_chars])
    extractor.close()
    return _normalise_whitespace("".join(extractor.parts))


def clean_description(
    markup: str, *, max_chars: int, max_input_chars: int = DEFAULT_MAX_INPUT_CHARS
) -> CleanedDescription:
    """Clean a description, cap it at `max_chars` and hash the full normalised text (FR-16)."""
    full = html_to_text(markup, max_input_chars=max_input_chars)
    input_was_cut = len(markup) > max_input_chars
    capped = full[:max_chars].rstrip()
    return CleanedDescription(
        text=capped,
        truncated=input_was_cut or len(full) > max_chars,
        description_hash=hashlib.sha256(full.encode("utf-8")).hexdigest(),
    )
