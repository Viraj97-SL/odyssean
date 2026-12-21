"""The words of the weekly snapshot: one list of sections shared by email and LinkedIn text.

Every figure here comes from `SnapshotData`. A suppressed value is written as "suppressed" and
no number is inferred; a move inside sampling noise is called that, and a trend is claimed only
when the alert rule (significant and at least two sources agree) holds.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from odyssean.domain.role_scope import SCOPE_PROSE, RoleScope, is_ai_ml_family
from odyssean.snapshot.labels import display_label
from odyssean.snapshot.models import Breakdown, SalaryStat, SnapshotData
from odyssean.snapshot.suppression import SUPPRESSED

PCT: Final = 100
SMALL_SHARE: Final = 0.095
EMAIL_LINES: Final = 10  # the email lists up to ten lines a section
COMPACT_LINES: Final = 5  # the LinkedIn text keeps five, and leaves out `EMAIL_ONLY`
COMPACT_MOVERS: Final = 3
EMAIL_ONLY: Final = frozenset({"pay_seniority", "pay_location", "pay_work_model", "employers"})
AI_ML_TITLE: Final = "AI/ML roles"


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


def _change(now: int, before: int | None, phrase: str) -> str:
    if not before:
        return ""
    return f", {(now - before) / before * PCT:+.0f}% {phrase} (n={before:,})"


def headline(data: SnapshotData) -> str:
    """Open roles in the week first, new postings second; each under the cell rule."""
    span = f"{data.week_start:%d %b} to {data.week_end:%d %b %Y}"
    if data.n_postings is None:
        return f"Week {data.week} ({span}): too few open roles to report a total."
    scope = SCOPE_PROSE[data.role_scope]
    text = f"{data.n_postings:,} open {scope} roles in week {data.week} ({span})"
    text += _change(data.n_postings, data.n_postings_prev_week, "on the week before") + "."
    if data.n_new is not None:
        text += f" {data.n_new:,} new this week"
        text += _change(data.n_new, data.n_new_prev_week, "vs last week") + "."
    return text


def _breakdown_lines(breakdown: Breakdown, limit: int) -> tuple[str, ...]:
    """Largest share first; a suppressed cell is named after the published ones, with no number."""
    shown = [c for c in breakdown.cells if not c.suppressed and c.share is not None and c.n]
    shown.sort(key=lambda c: (-(c.n or 0), c.label))
    lines = [f"{display_label(c.label)}: {pct(c.share or 0.0)} (n={c.n:,})" for c in shown]
    hidden = sorted(c.label for c in breakdown.cells if c not in shown)
    lines += [f"{display_label(label)}: {SUPPRESSED}" for label in hidden]
    return tuple(lines[:limit])


def _ai_ml(data: SnapshotData) -> tuple[str, ...]:
    """AI/ML roles as their own figure under the widened scope (SPEC-006 FR-22).

    It is the sum of the published AI/ML role-family cells, so it reveals nothing the breakdown
    does not; when one of those cells is withheld (FR-38) the figure is withheld as well.
    """
    if data.role_scope is not RoleScope.IT:
        return ()
    cells = [c for c in data.role_family.cells if is_ai_ml_family(c.label)]
    if not cells:
        return ()
    if any(c.suppressed or c.n is None or c.share is None for c in cells):
        return (f"{AI_ML_TITLE}: {SUPPRESSED}",)
    n = sum(c.n or 0 for c in cells)
    share = sum(c.share or 0.0 for c in cells)
    return (f"{AI_ML_TITLE}: {pct(share)} (n={n:,})",)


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
    """The combined figure, the same over the trailing window, and how many postings give pay."""
    if not data.salary:
        return ()
    combined = data.salary[0]
    lines = [_salary_line(combined, "All roles")]
    rolling = data.salary_rolling
    if rolling is not None and not rolling.suppressed and data.combined_series:
        weeks = len(data.combined_series)
        lines.append(_salary_line(rolling, f"Last {weeks} weeks, each role counted once"))
    if data.n_postings and not combined.suppressed:
        share = pct(combined.n / data.n_postings)
        lines.append(f"Postings that state pay: {share} (n={combined.n:,} of {data.n_postings:,})")
    return tuple(lines)


def _pay_groups(stats: Sequence[SalaryStat], limit: int) -> tuple[str, ...]:
    """The group with the most salaries first; groups under the minimum after, with no number."""
    ranked = sorted(stats, key=lambda s: (s.suppressed, -s.n if not s.suppressed else 0, s.group))
    return tuple(_salary_line(s, display_label(s.group)) for s in ranked[:limit])


def _employers(data: SnapshotData, limit: int) -> tuple[str, ...]:
    """Employers at or above the minimum (the aggregate lists no other), largest first."""
    return tuple(f"{c.name}: {c.n:,} open roles" for c in data.top_companies[:limit])


def _movers(data: SnapshotData, limit: int) -> tuple[str, ...]:
    lines = []
    for mover in (*data.rising_skills[:limit], *data.cooling_skills[:limit]):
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


def _is_withheld(line: str) -> bool:
    return line.endswith(f": {SUPPRESSED}")


def _all_sections(data: SnapshotData, max_lines: int) -> list[Section]:
    """Every section with lines, in the order a reader wants them (suppressed lines included)."""
    compact = max_lines < EMAIL_LINES
    movers = COMPACT_MOVERS if compact else max_lines
    sections = [
        Section("ai_ml", AI_ML_TITLE, _ai_ml(data)),
        Section("pay", "Pay", _pay(data)),
        Section("pay_role", "Pay by role", _pay_groups(data.salary[1:], max_lines)),
        Section("pay_seniority", "Pay by seniority", _pay_groups(data.salary_seniority, max_lines)),
        Section("pay_location", "Pay by location", _pay_groups(data.salary_location, max_lines)),
        Section(
            "pay_work_model", "Pay by work model", _pay_groups(data.salary_work_model, max_lines)
        ),
        Section("roles", "Which roles are hiring", _breakdown_lines(data.role_family, max_lines)),
        Section("skills", "Skills employers ask for", _breakdown_lines(data.top_skills, max_lines)),
        Section("movers", "Skills on the move", _movers(data, movers)),
        Section("employers", "Employers with the most open roles", _employers(data, max_lines)),
        Section("location", "Location", _breakdown_lines(data.location, max_lines)),
        Section("work_model", "Work model", _breakdown_lines(data.work_model, max_lines)),
        Section("seniority", "Seniority", _breakdown_lines(data.seniority, max_lines)),
        Section("sponsorship", "Visa sponsorship", _sponsorship(data)),
        Section("sources", "By source", _sources(data)),
        Section("trends", "Trends", _trends(data)),
    ]
    return [s for s in sections if s.lines and not (compact and s.key in EMAIL_ONLY)]


def build_sections(data: SnapshotData, max_lines: int = EMAIL_LINES) -> list[Section]:
    """Sections with at least one published figure; the rest are left out (ADR-0008).

    `max_lines` is the most lines a list carries: `EMAIL_LINES` for the email, `COMPACT_LINES`
    for the LinkedIn text, which also leaves out the sections in `EMAIL_ONLY`.
    """
    sections = _all_sections(data, max_lines)
    return [s for s in sections if not all(_is_withheld(x) for x in s.lines)]


def withheld_titles(data: SnapshotData) -> list[str]:
    """Titles of sections left out because every figure in them is under the cell rule."""
    sections = _all_sections(data, EMAIL_LINES)
    return [s.title for s in sections if all(_is_withheld(x) for x in s.lines)]
