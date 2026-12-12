"""Repeated-block recognition (A40; FR-12): fill work history and education only when understood.

A block family is recognised only when its name is a known one (employment, education and close
synonyms), its indices run 0..n-1 without gaps, every block has the same set of known sub-fields
and none of them is unknown. Anything else that looks like a block (`<prefix>[<n>][<field>]`) is
unrecognised: its fields are left to the user with a flag, never guessed.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Final

from odyssean.apply.schema.dom_snapshot import DomSnapshot

_BLOCK_NAME: Final = re.compile(r"^(?P<prefix>.+?)\[(?P<index>\d{1,3})\]\[(?P<sub>[^\[\]]+)\]$")
_FAMILY_NAME: Final = re.compile(r"([A-Za-z_]+)\]?$")
KNOWN_FAMILIES: Final[dict[str, frozenset[str]]] = {
    "employment": frozenset({"company", "title", "start", "end", "summary", "location"}),
    "work_history": frozenset({"company", "title", "start", "end", "summary", "location"}),
    "education": frozenset({"school", "institution", "degree", "field", "year", "start", "end"}),
}


@dataclass(frozen=True)
class BlockReport:
    recognised: frozenset[str]  # field names of blocks that are understood
    unrecognised: frozenset[str]  # field names of blocks that are not

    def allows(self, name: str) -> bool:
        return name not in self.unrecognised


def _family(prefix: str) -> str:
    match = _FAMILY_NAME.search(prefix)
    return match.group(1).casefold() if match else ""


def recognise_blocks(snapshot: DomSnapshot) -> BlockReport:
    """Group block-looking names by prefix and decide, per prefix, whether it is understood."""
    groups: dict[str, dict[int, dict[str, str]]] = defaultdict(lambda: defaultdict(dict))
    for item in snapshot.fields:
        match = _BLOCK_NAME.match(item.name)
        if match:
            groups[match["prefix"]][int(match["index"])][match["sub"]] = item.name
    recognised: set[str] = set()
    unrecognised: set[str] = set()
    for prefix, blocks in groups.items():
        names = {n for subs in blocks.values() for n in subs.values()}
        (recognised if _is_understood(prefix, blocks) else unrecognised).update(names)
    return BlockReport(frozenset(recognised), frozenset(unrecognised))


def _is_understood(prefix: str, blocks: dict[int, dict[str, str]]) -> bool:
    known = KNOWN_FAMILIES.get(_family(prefix))
    if known is None or sorted(blocks) != list(range(len(blocks))):
        return False
    shapes = {frozenset(subs) for subs in blocks.values()}
    return len(shapes) == 1 and next(iter(shapes)) <= known
