"""`SnapshotData`: the typed, aggregates-only output of the snapshot builder (FR-37, FR-44).

Charts, the email and the LinkedIn text are built on this model and nothing else. It carries
counts, shares, intervals and the "suppressed" marker; never a job id, description text or any
row-level data. Fields are documented in docs/plans/notes/T59.md.

The base population is open roles in the ISO week (ADR-0008); `n_new` is the secondary figure.

Conventions: shares are fractions in 0..1; `delta_*_pp` are percentage points (share difference
times 100) against the previous ISO week; a value hidden by FR-38 is `None` with
`suppressed=True`.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

from odyssean.domain.role_scope import DEFAULT_SNAPSHOT_ROLE_SCOPE, RoleScope
from odyssean.snapshot.stats import TrendResult

SNAPSHOT_SCHEMA_VERSION = 2  # 2: the base population is open roles (ADR-0008)
Direction = Literal["rising", "cooling"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class Interval(_Frozen):
    """A 95% interval."""

    low: float
    high: float


class Cell(_Frozen):
    """One category of a breakdown. `n` and `share` are None when the cell is suppressed."""

    label: str
    n: int | None
    share: float | None
    share_interval: Interval | None  # Wilson
    delta_share_pp: float | None  # vs previous week; None when either week is too small
    suppressed: bool
    reason: Literal["small", "complementary"] | None = None


class Breakdown(_Frozen):
    """A categorical breakdown of the week's postings (role family, seniority, ...)."""

    name: str
    total: int | None  # None when the total itself is suppressed or deliberately unpublished
    total_suppressed: bool
    cells: tuple[Cell, ...]


class SalaryStat(_Frozen):
    """Annual GBP pay for one group: quartiles and a bootstrap interval for the median."""

    group: str
    n: int
    suppressed: bool  # n below the minimum: no figure is shown
    p25: float | None
    median: float | None
    p75: float | None
    median_interval: Interval | None


class SkillMover(_Frozen):
    """A skill whose share of postings moved week on week (both weeks at or above the minimum)."""

    label: str
    direction: Direction
    n_this_week: int
    n_prev_week: int
    share_this_week: float
    share_prev_week: float
    delta_share_pp: float
    intervals_overlap: bool  # True: the move is within sampling noise, label it so


class ShareFigure(_Frozen):
    """A share among postings where the attribute is known (sponsorship)."""

    name: str
    n_known: int
    n_yes: int | None
    share: float | None
    share_interval: Interval | None
    suppressed: bool


class CompanyCount(_Frozen):
    """Postings per company; only companies at or above the minimum are ever listed."""

    name: str
    n: int


class SourceFigures(_Frozen):
    """One source's figures next to the combined ones (FR-44)."""

    source_id: str
    display_name: str
    n: int | None  # None when suppressed
    mix_share: float | None  # share of the combined postings this week
    suppressed: bool
    salary: SalaryStat


class WeekPoint(_Frozen):
    week: str  # ISO week, for example 2026-W50
    n: int | None  # None when suppressed
    share: float | None = None


class SourceSeries(_Frozen):
    """Weekly posting counts for one source (oldest first)."""

    source_id: str
    points: tuple[WeekPoint, ...]


class TrendSeries(_Frozen):
    """A weekly metric, raw and source-fixed-weight, with Mann-Kendall results (R-04).

    `values` and `fixed_weight_values` align with `weeks` (oldest first); None marks a week
    that is missing or too small. `alert` needs significance and at least two agreeing sources.
    """

    metric: str
    weeks: tuple[str, ...]
    values: tuple[float | None, ...]
    fixed_weight_values: tuple[float | None, ...]
    trend: TrendResult | None
    fixed_weight_trend: TrendResult | None
    sources_agreeing: int
    alert: bool


class SnapshotData(_Frozen):
    """Everything the charts and the email may show for one ISO week."""

    schema_version: int = SNAPSHOT_SCHEMA_VERSION
    week: str
    week_start: date
    week_end: date  # inclusive Sunday; also the data cut-off
    n_postings: int | None  # open roles in the week; None when suppressed (ADR-0008)
    n_postings_prev_week: int | None  # open roles the week before
    n_new: int | None = None  # postings that first appeared in the week; None when suppressed
    n_new_prev_week: int | None = None
    min_cell: int
    min_cell_override: bool
    role_family: Breakdown
    seniority: Breakdown
    work_model: Breakdown
    location: Breakdown
    top_skills: Breakdown
    rising_skills: tuple[SkillMover, ...]
    cooling_skills: tuple[SkillMover, ...]
    salary: tuple[SalaryStat, ...]  # first the combined figure, then per role family
    # Pay by one other dimension at a time; each group is under the same minimum (FR-38).
    salary_seniority: tuple[SalaryStat, ...] = ()
    salary_work_model: tuple[SalaryStat, ...] = ()
    salary_location: tuple[SalaryStat, ...] = ()
    sponsorship_licensed: ShareFigure
    sponsorship_offered: ShareFigure
    top_companies: tuple[CompanyCount, ...]
    sources: tuple[SourceFigures, ...] = ()
    source_series: tuple[SourceSeries, ...] = ()
    combined_series: tuple[WeekPoint, ...] = ()
    trends: tuple[TrendSeries, ...] = ()
    salary_rolling: SalaryStat | None = None  # same figure over the trailing window (FR-42)
    # SPEC-006 FR-22: the scope the role families and the wording follow.
    role_scope: RoleScope = DEFAULT_SNAPSHOT_ROLE_SCOPE
