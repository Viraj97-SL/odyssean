"""Opt-in external employer seeds (R-00 Q8, decision D5): listed, never bundled, off by default.

Each entry records where the list comes from and what is known about its licence. Selecting one
is the user's explicit choice; `selected_external_seeds([])` is empty, which is the default.
Fetching and mapping a list into employers is left to the command that uses it.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from pydantic import BaseModel, ConfigDict


class ExternalSeed(BaseModel):
    """An outside list of companies a user may choose to seed the registry from."""

    model_config = ConfigDict(frozen=True)

    seed_id: str
    display_name: str
    url: str
    licence_note: str
    bundled: bool = False


EXTERNAL_SEEDS: Final[tuple[ExternalSeed, ...]] = (
    ExternalSeed(
        seed_id="yc_oss",
        display_name="Y Combinator companies (yc-oss mirror)",
        url="https://github.com/yc-oss/api",
        licence_note=(
            "Unofficial community mirror of YC's public company directory, not a YC product. "
            "No licence was verified (R-03 S45): check the mirror's licence and YC's terms "
            "before use. Names and websites only; never bundled."
        ),
    ),
    ExternalSeed(
        seed_id="tech_nation_future_fifty",
        display_name="Tech Nation Future Fifty",
        url="https://technation.io/programmes/future-fifty",
        licence_note=(
            "Programme web pages with no open-data licence found (R-03 S42). Copy names by hand "
            "for your own search only; never bundled or redistributed."
        ),
    ),
)


def selected_external_seeds(opted_in: Iterable[str]) -> list[ExternalSeed]:
    """The external seeds the user opted into; none by default, unknown ids are an error."""
    wanted = list(dict.fromkeys(opted_in))
    known = {s.seed_id: s for s in EXTERNAL_SEEDS}
    unknown = [s for s in wanted if s not in known]
    if unknown:
        raise ValueError(f"unknown external seed: {', '.join(sorted(unknown))}")
    return [known[s] for s in wanted]
