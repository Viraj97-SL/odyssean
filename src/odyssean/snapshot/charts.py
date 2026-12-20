"""Chart PNGs for the weekly snapshot (FR-41, T64).

Every chart is drawn from `SnapshotData` and nothing else, at two LinkedIn sizes (1080x1350 and
1200x627), with labelled axes, n, the source attribution and the brand line. A suppressed value is
drawn as the word "suppressed", never as a number. A chart with nothing to show is omitted rather
than drawn empty. Figures are built without pyplot (no global state) and returned unrendered so
the validation gate (T66) can inspect them before any file is written.
"""

from __future__ import annotations

import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from matplotlib.axes import Axes
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter

from odyssean.domain.role_scope import SCOPE_PHRASES
from odyssean.snapshot.attribution import SnapshotNotes
from odyssean.snapshot.chart_style import (
    BASELINE,
    BLUE,
    CATEGORICAL,
    INK,
    INK_MUTED,
    INK_SECONDARY,
    LANDSCAPE,
    MARKERS,
    PORTRAIT,
    SIZES,
    STATUS_DOWN,
    STATUS_UP,
    SUPPRESSED_TEXT,
    VIOLET,
    CanvasSize,
    Frame,
    style_axes,
)
from odyssean.snapshot.labels import display_label
from odyssean.snapshot.models import Breakdown, SalaryStat, SnapshotData, WeekPoint

__all__ = ["LANDSCAPE", "PORTRAIT", "Chart", "build_charts", "render_png"]

PCT = 100
SMALL_SHARE = 0.095
MIN_POINTS = 2


@dataclass(frozen=True)
class Chart:
    """One drawn figure at one size; `key` is the chart, the filename adds the size."""

    key: str
    size: CanvasSize
    figure: Figure

    @property
    def filename(self) -> str:
        return f"{self.key}_{self.size.name}.png"


def render_png(figure: Figure) -> bytes:
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", dpi=figure.dpi, facecolor=figure.get_facecolor())
    return buffer.getvalue()


def _put(ax: Axes, x: float, y: float, label: str, **style: Any) -> None:
    """Place a text label in data coordinates."""
    ax.text(x, y, label, **style)


def pct(share: float) -> str:
    value = share * PCT
    return f"{value:.0f}%" if share >= SMALL_SHARE else f"{value:.1f}%"


def gbp(value: float) -> str:
    return f"£{value:,.0f}"


def _visible(breakdown: Breakdown) -> bool:
    return any(not c.suppressed for c in breakdown.cells)


def _bar_chart(
    frame: Frame, breakdown: Breakdown, xlabel: str, ylabel: str, *, color: str = BLUE
) -> None:
    cells = list(breakdown.cells)
    ax = frame.content_axes(left=0.27)
    style_axes(ax, grid_axis="x")
    ys = list(range(len(cells)))
    top = max(
        (c.share_interval.high if c.share_interval else (c.share or 0.0))
        for c in cells
        if not c.suppressed
    )
    limit = top * PCT * 1.45
    s = frame.s
    for y, cell in zip(ys, cells, strict=True):
        if cell.suppressed or cell.share is None or cell.n is None:
            _put(
                ax,
                0.5,
                y,
                SUPPRESSED_TEXT,
                va="center",
                ha="left",
                fontsize=11 * s,
                color=INK_MUTED,
                style="italic",
            )
            continue
        ax.barh(y, cell.share * PCT, color=color, height=0.62, zorder=3)
        end = cell.share * PCT
        if cell.share_interval is not None:
            low, high = cell.share_interval.low * PCT, cell.share_interval.high * PCT
            ax.plot([low, high], [y, y], color=INK, linewidth=1.4, zorder=4)
            end = high
        _put(
            ax,
            end + limit * 0.015,
            y,
            f"{pct(cell.share)}  (n={cell.n:,})",
            va="center",
            ha="left",
            fontsize=11 * s,
            color=INK,
        )
    ax.set_yticks(ys)
    ax.set_yticklabels([display_label(c.label) for c in cells], fontsize=12 * s, color=INK)
    ax.set_ylim(len(cells) - 0.5, -0.5)
    ax.set_xlim(0, limit)
    ax.set_xlabel(xlabel, color=INK_SECONDARY, fontsize=11 * s)
    ax.set_ylabel(ylabel, color=INK_SECONDARY, fontsize=11 * s)
    ax.tick_params(axis="x", labelsize=10 * s)


def _leader(breakdown: Breakdown, noun: str) -> str:
    shown = [c for c in breakdown.cells if not c.suppressed and c.share is not None]
    if not shown:
        return f"Too few postings to show {noun}."
    top = max(shown, key=lambda c: c.share or 0.0)
    lead = f"{display_label(top.label)} leads with {pct(top.share or 0.0)} of postings."
    return f"{lead} Whiskers: 95% interval."


def _breakdown_builder(
    key: str, title: str, attr: str, xlabel: str, ylabel: str, noun: str
) -> Callable[[SnapshotData, SnapshotNotes, CanvasSize], Figure | None]:
    def build(data: SnapshotData, notes: SnapshotNotes, size: CanvasSize) -> Figure | None:
        breakdown: Breakdown = getattr(data, attr)
        if not _visible(breakdown):
            return None
        frame = Frame(size, data, notes, title, _leader(breakdown, noun))
        _bar_chart(frame, breakdown, xlabel, ylabel)
        return frame.fig

    return build


HEADLINE_ROWS_FIT = 3  # rows that fit at full type size


def headline_title(data: SnapshotData) -> str:
    """The headline chart's title, worded for the snapshot's role scope (SPEC-006 FR-22)."""
    return f"This week in {SCOPE_PHRASES[data.role_scope]} hiring"


def _headline(data: SnapshotData, notes: SnapshotNotes, size: CanvasSize) -> Figure | None:
    frame = Frame(size, data, notes, headline_title(data), f"ISO week {data.week}")
    ax = frame.content_axes(axis_pad_px=0)
    ax.axis("off")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    combined = data.salary[0] if data.salary else None
    rows = _headline_rows(data, combined)
    s = frame.s * HEADLINE_ROWS_FIT / len(rows)  # more rows, smaller type
    for i, (label, value, detail) in enumerate(rows):
        row_h = 1 / len(rows)
        top = 1 - i * row_h
        muted = value == SUPPRESSED_TEXT
        _put(
            ax,
            0.0,
            top - 0.06 * row_h,
            label,
            va="top",
            ha="left",
            fontsize=14 * s,
            color=INK_SECONDARY,
        )
        _put(
            ax,
            0.0,
            top - 0.22 * row_h,
            value,
            va="top",
            ha="left",
            fontsize=(40 if not muted else 28) * s,
            fontweight="bold",
            color=INK_MUTED if muted else INK,
        )
        _put(
            ax,
            0.0,
            top - 0.70 * row_h,
            detail,
            va="top",
            ha="left",
            fontsize=12 * s,
            color=INK_SECONDARY,
        )
        if i:
            ax.plot([0, 1], [top, top], color=BASELINE, linewidth=1, transform=ax.transAxes)
    return frame.fig


def _headline_rows(data: SnapshotData, salary: SalaryStat | None) -> list[tuple[str, str, str]]:
    if data.n_postings is None:
        postings = ("Open roles this week", SUPPRESSED_TEXT, f"Fewer than {data.min_cell}")
    else:
        postings = (
            "Open roles this week",
            f"{data.n_postings:,}",
            _delta_text(data.n_postings, data.n_postings_prev_week),
        )
    if data.n_new is None:
        new = ("New this week", SUPPRESSED_TEXT, f"Fewer than {data.min_cell}")
    else:
        new = ("New this week", f"{data.n_new:,}", _delta_text(data.n_new, data.n_new_prev_week))
    if salary is None or salary.suppressed or salary.median is None:
        pay = ("Median advertised salary", SUPPRESSED_TEXT, f"Fewer than {data.min_cell} with pay")
    else:
        interval = salary.median_interval
        span = f"95% interval {gbp(interval.low)} to {gbp(interval.high)}, " if interval else ""
        pay = ("Median advertised salary", gbp(salary.median), f"{span}n={salary.n:,} with pay")
    sponsor = data.sponsorship_licensed
    if sponsor.suppressed or sponsor.share is None:
        lic = (
            "Roles at licensed visa sponsors",
            SUPPRESSED_TEXT,
            f"Fewer than {data.min_cell} known",
        )
    else:
        lic = (
            "Roles at licensed visa sponsors",
            pct(sponsor.share),
            f"n={sponsor.n_known:,} with a known employer",
        )
    return [postings, new, pay, lic]


def _delta_text(now: int, before: int | None) -> str:
    if before is None or before == 0:
        return "No comparison: last week was too small to show"
    change = (now - before) / before * PCT
    return f"{change:+.0f}% on last week (n={before:,})"


def _salary(data: SnapshotData, notes: SnapshotNotes, size: CanvasSize) -> Figure | None:
    stats = [s for s in data.salary if s.group != "All roles"]
    combined = data.salary[0] if data.salary else None
    rows = ([combined] if combined else []) + stats
    if not any(not r.suppressed for r in rows):
        return None
    subtitle = (
        "Annual GBP, midpoint of the posted range. Dot: median. Bar: 25th to 75th percentile."
    )
    frame = Frame(size, data, notes, "What the pay looks like", subtitle)
    ax = frame.content_axes(left=0.27)
    style_axes(ax, grid_axis="x")
    s = frame.s
    shown = [r.p75 for r in rows if r.p75 is not None]
    top = max(shown)
    low = min(r.p25 for r in rows if r.p25 is not None)
    for y, stat in enumerate(rows):
        if stat.suppressed or stat.median is None or stat.p25 is None or stat.p75 is None:
            _put(
                ax,
                low * 0.82,
                y,
                SUPPRESSED_TEXT,
                va="center",
                ha="left",
                fontsize=11 * s,
                color=INK_MUTED,
                style="italic",
            )
            continue
        color = VIOLET if y == 0 else BLUE
        ax.plot(
            [stat.p25, stat.p75],
            [y, y],
            color=color,
            linewidth=9,
            alpha=0.35,
            solid_capstyle="round",
            zorder=3,
        )
        ax.plot(stat.median, y, "o", color=color, markersize=9, zorder=4)
        _put(
            ax,
            stat.p75 + top * 0.02,
            y,
            f"{gbp(stat.median)}  (n={stat.n:,})",
            va="center",
            ha="left",
            fontsize=11 * s,
            color=INK,
        )
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels([display_label(r.group) for r in rows], fontsize=12 * s, color=INK)
    ax.set_ylim(len(rows) - 0.5, -0.5)
    ax.set_xlim(low * 0.8, top + (top - low * 0.8) * 0.75)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"£{v / 1000:.0f}k"))
    ax.set_xlabel("Annual salary (GBP)", color=INK_SECONDARY, fontsize=11 * s)
    ax.set_ylabel("Role family", color=INK_SECONDARY, fontsize=11 * s)
    ax.tick_params(axis="x", labelsize=10 * s)
    return frame.fig


def _movers(data: SnapshotData, notes: SnapshotNotes, size: CanvasSize) -> Figure | None:
    if not (data.rising_skills or data.cooling_skills):
        return None
    frame = Frame(
        size,
        data,
        notes,
        "Skills on the move",
        "Share of postings mentioning the skill, change on last week in percentage points (pp).",
    )
    ax = frame.content_axes(axis_pad_px=0)
    ax.axis("off")
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    s = frame.s
    columns = (
        (0.0, "Rising", STATUS_UP, "▲", data.rising_skills),
        (0.52, "Cooling", STATUS_DOWN, "▼", data.cooling_skills),
    )
    for x, heading, color, arrow, movers in columns:
        _put(
            ax,
            x,
            1.0,
            heading,
            va="top",
            ha="left",
            fontsize=18 * s,
            fontweight="bold",
            color=color,
        )
        if not movers:
            _put(
                ax, x, 0.88, "None this week", va="top", ha="left", fontsize=12 * s, color=INK_MUTED
            )
        for i, m in enumerate(movers):
            y = 0.88 - i * 0.16
            _put(ax, x, y, f"{arrow} {m.label}", va="top", ha="left", fontsize=13 * s, color=INK)
            note = "within noise" if m.intervals_overlap else "outside noise"
            _put(
                ax,
                x,
                y - 0.055,
                f"{m.delta_share_pp:+.1f} pp, n={m.n_this_week:,}, {note}",
                va="top",
                ha="left",
                fontsize=10 * s,
                color=INK_SECONDARY,
            )
    return frame.fig


def _segments(points: Sequence[WeekPoint]) -> list[list[tuple[int, int]]]:
    """Runs of consecutive weeks that have a figure, so a gap is a gap and never a zero."""
    runs: list[list[tuple[int, int]]] = []
    for i, p in enumerate(points):
        if p.n is None:
            runs.append([]) if runs and runs[-1] else None
            continue
        if not runs or not runs[-1]:
            runs.append([])
        runs[-1].append((i, p.n))
    return [r for r in runs if r]


def _plot_series(
    ax: Axes, points: Sequence[WeekPoint], label: str, color: str, marker: str, width: float
) -> None:
    for k, run in enumerate(_segments(points)):
        ax.plot(
            [x for x, _ in run],
            [y for _, y in run],
            color=color,
            marker=marker,
            linewidth=width,
            markersize=6,
            label=label if k == 0 else None,
            zorder=3,
        )


def _volume(data: SnapshotData, notes: SnapshotNotes, size: CanvasSize) -> Figure | None:
    if sum(p.n is not None for p in data.combined_series) < MIN_POINTS:
        return None
    sub = (
        "Canonical postings per ISO week, combined and by source. Gaps are weeks too small to show."
    )
    frame = Frame(size, data, notes, "Posting volume by week", sub, top_pad_px=44)
    ax = frame.content_axes(left=0.06)
    style_axes(ax, grid_axis="y")
    s = frame.s
    first = next(i for i, p in enumerate(data.combined_series) if p.n is not None)
    combined = data.combined_series[first:]
    _plot_series(ax, combined, "All sources", INK, "o", 3.0)
    for i, series in enumerate(data.source_series):
        name = next(
            (f.display_name for f in data.sources if f.source_id == series.source_id),
            series.source_id,
        )
        _plot_series(
            ax,
            series.points[first:],
            name,
            CATEGORICAL[i % len(CATEGORICAL)],
            MARKERS[(i + 1) % len(MARKERS)],
            1.8,
        )
    weeks = [p.week.split("-")[-1] for p in combined]
    ax.set_xticks(range(len(weeks)))
    ax.set_xticklabels(weeks, fontsize=10 * s)
    ax.set_xlim(-0.3, len(weeks) - 0.7)
    ax.set_ylim(bottom=0)
    ax.set_xlabel("ISO week", color=INK_SECONDARY, fontsize=11 * s)
    ax.set_ylabel("Postings per week", color=INK_SECONDARY, fontsize=11 * s)
    ax.legend(
        loc="lower left",
        bbox_to_anchor=(0, 1.02),
        ncol=3,
        frameon=False,
        fontsize=10 * s,
    )
    return frame.fig


Builder = Callable[[SnapshotData, SnapshotNotes, CanvasSize], Figure | None]
BUILDERS: tuple[tuple[str, Builder], ...] = (
    ("headline", _headline),
    (
        "role_family",
        _breakdown_builder(
            "role_family",
            "Which roles are hiring",
            "role_family",
            "Share of postings (%)",
            "Role family",
            "role families",
        ),
    ),
    (
        "top_skills",
        _breakdown_builder(
            "top_skills",
            "Skills employers ask for",
            "top_skills",
            "Share of postings mentioning the skill (%)",
            "Skill",
            "skills",
        ),
    ),
    ("salary", _salary),
    (
        "seniority",
        _breakdown_builder(
            "seniority",
            "How senior the roles are",
            "seniority",
            "Share of postings (%)",
            "Seniority",
            "seniority levels",
        ),
    ),
    (
        "work_model",
        _breakdown_builder(
            "work_model",
            "Where the work happens",
            "work_model",
            "Share of postings (%)",
            "Work model",
            "work models",
        ),
    ),
    (
        "location",
        _breakdown_builder(
            "location",
            "London and the rest of the UK",
            "location",
            "Share of postings (%)",
            "Location",
            "locations",
        ),
    ),
    ("movers", _movers),
    ("volume", _volume),
)


def build_charts(data: SnapshotData, notes: SnapshotNotes) -> list[Chart]:
    """Every chart that has something to show, at every size, unrendered."""
    charts: list[Chart] = []
    for size in SIZES:
        for key, builder in BUILDERS:
            figure = builder(data, notes, size)
            if figure is not None:
                charts.append(Chart(key=key, size=size, figure=figure))
    return charts
