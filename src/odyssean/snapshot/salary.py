"""Salary statistics for one group: quartiles and a bootstrap interval for the median (FR-38)."""

from __future__ import annotations

import zlib
from collections.abc import Sequence
from typing import Final

from odyssean.snapshot.models import Interval, SalaryStat
from odyssean.snapshot.rows import PostingRow
from odyssean.snapshot.stats import bootstrap_median_interval, percentile

COMBINED: Final = "All roles"


def salary_stat(group: str, rows: Sequence[PostingRow], min_cell: int, seed_key: str) -> SalaryStat:
    """Quartiles and a median interval; hidden below the minimum sample (FR-38)."""
    values = [r.salary_gbp for r in rows if r.salary_gbp is not None]
    if len(values) < min_cell:
        return SalaryStat(
            group=group,
            n=len(values),
            suppressed=True,
            p25=None,
            median=None,
            p75=None,
            median_interval=None,
        )
    bounds = bootstrap_median_interval(values, seed=zlib.crc32(seed_key.encode()))
    return SalaryStat(
        group=group,
        n=len(values),
        suppressed=False,
        p25=percentile(values, 25),
        median=percentile(values, 50),
        p75=percentile(values, 75),
        median_interval=None if bounds is None else Interval(low=bounds[0], high=bounds[1]),
    )
