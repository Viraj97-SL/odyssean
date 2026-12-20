"""Palette, canvas sizes and the shared frame of every snapshot chart (FR-41).

The palette is the validated light-mode set carried over from the v0.x carousel: dark ink on a
near-white surface, categorical hues in a fixed order, one hue for magnitude. Colour is never the
only carrier of meaning: values are direct-labelled and series differ by marker as well.
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass
from typing import Final, Literal

from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle

from odyssean.snapshot.attribution import SnapshotNotes, brand_line
from odyssean.snapshot.models import SnapshotData

DPI: Final = 100
SURFACE: Final = "#fcfcfb"
INK: Final = "#0b0b0b"
INK_SECONDARY: Final = "#52514e"
INK_MUTED: Final = "#6b6a65"
GRIDLINE: Final = "#e1e0d9"
BASELINE: Final = "#c3c2b7"
BLUE: Final = "#2a78d6"
AQUA: Final = "#1baf7a"
VIOLET: Final = "#4a3aa7"
ORANGE: Final = "#eb6834"
YELLOW: Final = "#eda100"
CATEGORICAL: Final = (BLUE, ORANGE, AQUA, VIOLET, YELLOW)
MARKERS: Final = ("o", "s", "^", "D", "v")
STATUS_UP: Final = "#0a7a0a"
STATUS_DOWN: Final = "#b02f2f"
SUPPRESSED_TEXT: Final = "suppressed"


@dataclass(frozen=True)
class CanvasSize:
    """A LinkedIn image size in pixels; `scale` shrinks type and spacing for the short canvas."""

    name: str
    width: int
    height: int
    scale: float


PORTRAIT: Final = CanvasSize("portrait", 1080, 1350, 1.0)  # carousel
LANDSCAPE: Final = CanvasSize("landscape", 1200, 627, 0.85)  # link share
SIZES: Final = (PORTRAIT, LANDSCAPE)

MARGIN_PX: Final = 56
PT_TO_PX: Final = DPI / 72


class Frame:
    """A blank slide with brand line, title, subtitle and footer; charts draw inside `content`."""

    def __init__(
        self,
        size: CanvasSize,
        data: SnapshotData,
        notes: SnapshotNotes,
        title: str,
        subtitle: str,
        *,
        top_pad_px: float = 0,
    ) -> None:
        self.size = size
        self.s = size.scale
        self.fig = Figure(figsize=(size.width / DPI, size.height / DPI), dpi=DPI, facecolor=SURFACE)
        FigureCanvasAgg(self.fig)
        self._brand_line = brand_line(data.role_scope)
        self._header(title, subtitle)
        self._footer(data, notes)
        self.top_pad_px = top_pad_px

    def _x(self, px: float) -> float:
        return px / self.size.width

    def _y_from_top(self, px: float) -> float:
        return 1 - px / self.size.height

    def _header(self, title: str, subtitle: str) -> None:
        s, margin = self.s, MARGIN_PX * self.s
        self.fig.add_artist(
            Rectangle(
                (self._x(margin), self._y_from_top(40 * s)),
                self._x(8 * s),
                16 * s / self.size.height,
                transform=self.fig.transFigure,
                facecolor=VIOLET,
                edgecolor="none",
            )
        )
        self.fig.text(
            self._x(margin + 18 * s),
            self._y_from_top(26 * s),
            self._brand_line,
            fontsize=11 * s,
            color=INK_SECONDARY,
            va="center",
            ha="left",
            fontweight="bold",
        )
        self.fig.text(
            self._x(margin),
            self._y_from_top(62 * s),
            title,
            fontsize=26 * s,
            color=INK,
            va="top",
            ha="left",
            fontweight="bold",
        )
        wrapped = textwrap.fill(subtitle, self._chars(13 * s))
        self.fig.text(
            self._x(margin),
            self._y_from_top(62 * s + 26 * s * PT_TO_PX + 8 * s),
            wrapped,
            fontsize=13 * s,
            color=INK_SECONDARY,
            va="top",
            ha="left",
        )
        self.header_px = 62 * s + 26 * s * PT_TO_PX + 8 * s + 2 * 13 * s * PT_TO_PX * 1.3 + 14 * s

    def _chars(self, fontsize_pt: float) -> int:
        usable = self.size.width - 2 * MARGIN_PX * self.s
        return max(20, int(usable / (fontsize_pt * PT_TO_PX * 0.56)))

    def _footer(self, data: SnapshotData, notes: SnapshotNotes) -> None:
        s, margin = self.s, MARGIN_PX * self.s
        n = f"{data.n_postings:,}" if data.n_postings is not None else f"under {data.min_cell}"
        counted = (
            f"n = {n} open roles, ISO week {data.week} "
            f"({data.week_start:%d %b} to {data.week_end:%d %b %Y}). "
            f"Figures under {data.min_cell} are suppressed."
        )
        sources = textwrap.fill(notes.footer(), self._chars(10 * s))
        fs = 10 * s
        self.fig.text(
            self._x(margin),
            self._y_from_top(self.size.height - 20 * s),
            counted,
            fontsize=fs,
            color=INK_SECONDARY,
            va="bottom",
            ha="left",
        )
        self.fig.text(
            self._x(margin),
            self._y_from_top(self.size.height - 20 * s - fs * PT_TO_PX * 1.7),
            sources,
            fontsize=fs,
            color=INK_MUTED,
            va="bottom",
            ha="left",
        )
        lines = sources.count("\n") + 1
        self.footer_px = 20 * s + fs * PT_TO_PX * (1.7 + 1.35 * lines) + 12 * s

    def content_axes(
        self, *, left: float = 0.0, axis_pad_px: float = 62, max_height_px: float | None = None
    ) -> Axes:
        """The plotting area; `left` is a fraction of the width reserved for category labels."""
        s, w, h = self.s, self.size.width, self.size.height
        x0 = MARGIN_PX * s + left * (w - 2 * MARGIN_PX * s)
        x1 = w - MARGIN_PX * s
        y0 = self.footer_px + axis_pad_px * s
        y1 = h - self.header_px - self.top_pad_px * s
        if max_height_px is not None:
            y0 = max(y0, y1 - max_height_px * s)
        return self.fig.add_axes((x0 / w, y0 / h, (x1 - x0) / w, max(y1 - y0, 40) / h))


def style_axes(ax: Axes, *, grid_axis: Literal["x", "y"] = "x") -> None:
    """Quiet frame: no top/right spines, light gridlines behind the data."""
    ax.set_facecolor(SURFACE)
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color(BASELINE)
    ax.tick_params(colors=INK_SECONDARY)
    ax.grid(axis=grid_axis, color=GRIDLINE, linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
