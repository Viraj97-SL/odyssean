"""Synthetic snapshot weeks for analyst tests: fictional figures only, no network, no keys."""

from __future__ import annotations

from odyssean.agents.analyst.ledger import Ledger
from odyssean.agents.analyst.source import MetricCell, StaticMetricSource
from odyssean.agents.analyst.tools import AnalystTools, CompareArgs, GetMetricArgs

WEEK = "2026-W50"
PREV = "2026-W49"


def cell(
    week: str,
    metric: str,
    *,
    value: float | None = None,
    n: int | None = None,
    suppressed: bool = False,
    dimension: str | None = None,
    key: str | None = None,
    dimension2: str | None = None,
    key2: str | None = None,
) -> MetricCell:
    return MetricCell(
        week=week,
        metric=metric,
        dimension=dimension,
        key=key,
        dimension2=dimension2,
        key2=key2,
        value=None if suppressed else value,
        n=None if suppressed else n,
        suppressed=suppressed,
    )


def sample_cells() -> list[MetricCell]:
    """Two weeks: open roles 400 -> 460, a 12.34% role share, one suppressed cell, GBP median."""
    cells: list[MetricCell] = []
    for week, roles, share, median in ((PREV, 400, 0.1, 61000.0), (WEEK, 460, 0.1234, 62345.0)):
        cells.append(cell(week, "open_roles", n=roles))
        cells.append(
            cell(
                week,
                "breakdown_cell",
                value=share,
                n=int(roles * share),
                dimension="role_family",
                key="ml_engineer",
            )
        )
        cells.append(
            cell(
                week,
                "salary_median",
                value=median,
                n=120,
                dimension="group",
                key="combined",
            )
        )
    cells.append(
        cell(
            WEEK,
            "breakdown_cell",
            suppressed=True,
            dimension="role_family",
            key="quant_researcher",
        )
    )
    cells.append(
        cell(
            PREV,
            "breakdown_cell",
            value=0.05,
            n=21,
            dimension="role_family",
            key="quant_researcher",
        )
    )
    return cells


def make_tools(cells: list[MetricCell] | None = None) -> AnalystTools:
    source = StaticMetricSource(cells if cells is not None else sample_cells())
    return AnalystTools(source, Ledger())


class Refs:
    """Reference ids a model would have seen: it ran the tools first."""

    def __init__(self) -> None:
        self.tools: AnalystTools = make_tools()
        opened = self.tools.get_metric(GetMetricArgs(week=WEEK, metric="open_roles"))
        share = self.tools.get_metric(
            GetMetricArgs(
                week=WEEK, metric="breakdown_cell", dimension="role_family", key="ml_engineer"
            )
        )
        pay = self.tools.get_metric(
            GetMetricArgs(week=WEEK, metric="salary_median", dimension="group", key="combined")
        )
        change = self.tools.compare_weeks(
            CompareArgs(from_week=PREV, to_week=WEEK, metric="open_roles")
        )
        share_change = self.tools.compare_weeks(
            CompareArgs(
                from_week=PREV,
                to_week=WEEK,
                metric="breakdown_cell",
                dimension="role_family",
                key="ml_engineer",
            )
        )
        assert opened.cell
        assert share.cell
        assert pay.cell
        assert change.ref
        assert share_change.ref
        self.opened, self.share, self.pay = opened.cell.ref, share.cell.ref, pay.cell.ref
        self.change, self.share_change = change.ref, share_change.ref

    @property
    def ledger(self) -> Ledger:
        return self.tools.ledger
