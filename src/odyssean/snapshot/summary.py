"""The words of the weekly snapshot: one list of sections shared by email and LinkedIn text.

Every figure here comes from `SnapshotData`. A suppressed value is written as "suppressed" and
no number is inferred; a move inside sampling noise is called that, and a trend is claimed only
when the alert rule (significant and at least two sources agree) holds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from odyssean.snapshot.labels import display_label
from odyssean.snapshot.models import Breakdown, SalaryStat, SnapshotData
from odyssean.snapshot.suppression import SUPPRESSED

PCT: Final = 100
SMALL_SHARE: Final = 0.095
TOP_LINES: Final = 5


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    lines: tuple[str, ...]


def pct(share: float) -> str:
    value = share * PCT
    return f"{value:.0f}%" if share >= SMALL_SHARE else f"{value:.1f}%"


def gbp(value: float) -> str:
    return f"£{value:,.0f}"


def headline(data: SnapshotData) -> str:
    span = f"{data.week_start:%d %b} to {data.week_end:%d %b %Y}"
    if data.n_postings is None:
        return f"Week {data.week} ({span}): too few postings to report a total."
    text = f"{data.n_postings:,} new UK AI and ML job postings in week {data.week} ({span})"
    before = data.n_postings_prev_week
    if before:
        change = (data.n_postings - before) / before * PCT
        return f"{text}, {change:+.0f}% on the week before (n={before:,})."
    return f"{text}."


def _breakdown_lines(breakdown: Breakdown, limit: int = TOP_LINES) -> tuple[str, ...]:
    lines = []
    for cell in breakdown.cells[:limit]:
        label = display_label(cell.label)
        if cell.suppressed or cell.share is None or cell.n is None:
            lines.append(f"{label}: {SUPPRESSED}")
        else:
            lines.append(f"{label}: {pct(cell.share)} (n={cell.n:,})")
    return tuple(lines)


def _salary_line(stat: SalaryStat, label: str) -> str:
    if stat.suppressed or stat.median is None or stat.p25 is None or stat.p75 is None:
        return f"{label}: {SUPPRESSED}"
    interval = stat.median_interval
    span = f", 95% interval {gbp(interval.low)} to {gbp(interval.high)}" if interval else ""
    return (
        f"{label}: median {gbp(stat.median)}{span}; middle half {gbp(stat.p25)} to "
        f"{gbp(stat.p75)} (n={stat.n:,} with pay)"
    )


def _pay(data: SnapshotData) -> tuple[str, ...]:
    if not data.salary:
        return ()
    lines = [_salary_line(data.salary[0], "All roles")]
    lines += [_salary_line(s, display_label(s.group)) for s in data.salary[1:TOP_LINES]]
    return tuple(lines)


def _movers(data: SnapshotData) -> tuple[str, ...]:
    lines = []
    for mover in (*data.rising_skills[:3], *data.cooling_skills[:3]):
        noise = "within sampling noise" if mover.intervals_overlap else "outside sampling noise"
        arrow = "up" if mover.direction == "rising" else "down"
        lines.append(f"{mover.label}: {arrow} {abs(mover.delta_share_pp):.1f} pp, {noise}")
    return tuple(lines)


def _sponsorship(data: SnapshotData) -> tuple[str, ...]:
    lines = []
    for figure, name, text in (
        (data.sponsorship_licensed, "Licensed sponsors", "of postings with a known employer"),
        (data.sponsorship_offered, "Sponsorship offered", "of postings that state a position"),
    ):
        if figure.suppressed or figure.share is None:
            lines.append(f"{name}: {SUPPRESSED}")
        else:
            lines.append(f"{name}: {pct(figure.share)} {text} (n={figure.n_known:,})")
    return tuple(lines)


def _sources(data: SnapshotData) -> tuple[str, ...]:
    lines = []
    for source in data.sources:
        if source.suppressed or source.mix_share is None or source.n is None:
            lines.append(f"{source.display_name}: {SUPPRESSED}")
            continue
        pay = source.salary.median
        median = f", median pay {gbp(pay)}" if pay is not None else ""
        lines.append(
            f"{source.display_name}: {pct(source.mix_share)} of postings (n={source.n:,}){median}"
        )
    return tuple(lines)


def _trends(data: SnapshotData) -> tuple[str, ...]:
    lines = []
    for series in data.trends:
        if not series.alert or series.trend is None:
            continue
        name = (
            display_label(series.metric.split(":")[-1])
            if ":" in series.metric
            else "Posting volume"
        )
        lines.append(
            f"{name}: {series.trend.direction} over {series.trend.n} weeks "
            f"(p={series.trend.p_value:.3f}, {series.sources_agreeing} sources agree)"
        )
    return tuple(lines)


def build_sections(data: SnapshotData) -> list[Section]:
    """Sections in the order a reader wants them; empty sections are dropped."""
    sections = [
        Section("pay", "Pay", _pay(data)),
        Section("roles", "Which roles are hiring", _breakdown_lines(data.role_family)),
        Section("skills", "Skills employers ask for", _breakdown_lines(data.top_skills)),
        Section("movers", "Skills on the move", _movers(data)),
        Section("location", "Location", _breakdown_lines(data.location)),
        Section("work_model", "Work model", _breakdown_lines(data.work_model)),
        Section("seniority", "Seniority", _breakdown_lines(data.seniority)),
        Section("sponsorship", "Visa sponsorship", _sponsorship(data)),
        Section("sources", "By source", _sources(data)),
        Section("trends", "Trends", _trends(data)),
    ]
    return [s for s in sections if s.lines]
