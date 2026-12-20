"""Attribution, non-commercial statement and methodology note (FR-39).

Everything here is derived from the declared `SourcePolicy` text and the aggregates, so the email
and the charts can carry it without further wording. The source mix passes through the same
small-cell rules as every other breakdown: a small source is named but its share is withheld.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from typing import Final

from pydantic import BaseModel, ConfigDict

from odyssean.domain.policy import Publication, SourcePolicy
from odyssean.domain.role_scope import SCOPE_PHRASES, SCOPE_PROSE, RoleScope
from odyssean.snapshot.models import SnapshotData
from odyssean.snapshot.suppression import SUPPRESSED, MinCell, suppress_breakdown

BRAND: Final = "Westwatch"


def weekly_title(scope: RoleScope) -> str:
    """The publication's name for a scope: "UK AI/ML Jobs Weekly" unless widened (FR-22)."""
    return f"{SCOPE_PHRASES[scope]} Jobs Weekly"


def brand_line(scope: RoleScope) -> str:
    return f"{BRAND} · {weekly_title(scope)}"


BRAND_LINE: Final = brand_line(RoleScope.AI_ML)
DATE_FORMAT: Final = "%d %b"
PCT: Final = 100


class SourceMixEntry(BaseModel):
    """One source's share of the combined postings; withheld when suppressed."""

    model_config = ConfigDict(frozen=True)

    source_id: str
    display_name: str
    share: float | None
    suppressed: bool


class MethodologyNote(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_mix: tuple[SourceMixEntry, ...]
    date_range: tuple[date, date]
    text: str


class SnapshotNotes(BaseModel):
    """What every rendered output must carry besides the figures."""

    model_config = ConfigDict(frozen=True)

    attributions: tuple[str, ...]
    noncommercial_statement: str | None
    methodology: MethodologyNote

    def footer(self) -> str:
        """One line for chart footers and the email: the attribution strings."""
        return "Sources: " + "; ".join(self.attributions)


def _mix(
    included: list[SourcePolicy], counts: Mapping[str, int], min_cell: int
) -> tuple[SourceMixEntry, ...]:
    own = {p.source_id: counts.get(p.source_id, 0) for p in included}
    total = sum(own.values())
    result = suppress_breakdown(own, min_cell=MinCell(min_cell))
    names = {p.source_id: p.display_name for p in included}
    return tuple(
        SourceMixEntry(
            source_id=c.label,
            display_name=names[c.label],
            share=None if c.suppressed or c.n is None else c.n / total,
            suppressed=c.suppressed,
        )
        for c in sorted(result.cells, key=lambda c: (-(c.n or 0), c.label))
    )


def _mix_text(mix: tuple[SourceMixEntry, ...]) -> str:
    parts = [
        f"{e.display_name} ({SUPPRESSED})"
        if e.share is None
        else f"{e.display_name} {round(e.share * PCT)}%"
        for e in mix
    ]
    return ", ".join(parts)


def _methodology_text(data: SnapshotData, mix: tuple[SourceMixEntry, ...]) -> str:
    start = data.week_start.strftime(DATE_FORMAT)
    end = f"{data.week_end.strftime(DATE_FORMAT)} {data.week_end.year}"
    n = data.min_cell
    override = (
        f" The minimum cell size was lowered to {n} by an explicit maintainer override."
        if data.min_cell_override
        else ""
    )
    scope = SCOPE_PROSE[data.role_scope]
    return (
        f"{BRAND} counts open {scope} roles in the week from {start} to {end} "
        f"(ISO week {data.week}): postings that were live at any point in the week, meaning "
        "first seen by us on or before its last day and not closed before its first day (a "
        "posting that is not seen again stays open for a week). "
        "A posting is counted as new in the week it was first published (its posted date, or "
        "the day we first saw it when it has none), and new postings are a secondary figure. "
        "Week-on-week changes compare open roles with open roles and new with new. "
        f"Source mix: {_mix_text(mix)}. "
        "Duplicate postings, within and across sources, are merged before counting, so each "
        "role is counted once. "
        f"Any figure based on fewer than {n} postings is shown as {SUPPRESSED}, and a second "
        "figure is hidden where it would let the first be worked out from a total. "
        f"Pay figures need at least {n} postings with a stated salary and are annual GBP. "
        "Shares carry 95% Wilson intervals and medians a bootstrap interval. Trends are tested "
        "only with six or more weeks of data, and are compared with an index that holds the "
        "source mix fixed, because a change in sources can move a raw figure."
        f"{override}"
    )


def _noncommercial(policies: Iterable[SourcePolicy]) -> str | None:
    names = sorted(
        p.display_name for p in policies if p.publication is Publication.AGGREGATE_NONCOMMERCIAL
    )
    if not names:
        return None
    return (
        f"{BRAND} is a non-commercial publication: it is free, carries no advertising and is "
        "not sold. It includes data from sources whose terms allow non-commercial use only: "
        f"{', '.join(names)}."
    )


def build_notes(
    data: SnapshotData,
    *,
    included: Iterable[SourcePolicy],
    source_counts: Mapping[str, int],
    reference: Iterable[SourcePolicy] = (),
) -> SnapshotNotes:
    """Attribution, statement and methodology for the sources that actually contributed.

    `reference` policies (for example the sponsor register) are cited only when the figure they
    feed is published.
    """
    used = list(included)
    cited = used + (list(reference) if not data.sponsorship_licensed.suppressed else [])
    mix = _mix(used, source_counts, data.min_cell)
    return SnapshotNotes(
        attributions=tuple(sorted({p.attribution.strip() for p in cited})),
        noncommercial_statement=_noncommercial(cited),
        methodology=MethodologyNote(
            source_mix=mix,
            date_range=(data.week_start, data.week_end),
            text=_methodology_text(data, mix),
        ),
    )
