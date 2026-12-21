"""Lines that carry no CV content (FR-3). Stdlib only, offsets preserved.

A rule under a heading (`--------`, `========`, `________`) and a driving-licence line are
blanked: their characters become spaces, so every other offset in the text stays valid (the same
contract as `cv.protected`). A rule would otherwise be read as the first line of a section, and
a driving-licence line as a skill.
"""

from __future__ import annotations

import re
from typing import Final

_RULE: Final = re.compile(r"^\s*[-_=~*#.\u00b7\u2022\u2500\u2501\u2550\u2014\u2013]{3,}\s*$")
_DRIVING_LICENCE: Final = re.compile(
    r"^\s*(?:(?:full|clean|current|valid|uk|and)[\s,]+)*driving\s+licen[cs]e\b.{0,40}$",
    re.IGNORECASE,
)


def is_noise_line(line: str) -> bool:
    """True for a rule line or a driving-licence line."""
    return _RULE.match(line) is not None or _DRIVING_LICENCE.match(line) is not None


def blank_noise(text: str) -> str:
    """Blank every noise line; the text keeps its length and all other offsets."""
    return "\n".join(" " * len(line) if is_noise_line(line) else line for line in text.split("\n"))
