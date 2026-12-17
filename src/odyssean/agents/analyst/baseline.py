"""The template commentary the LLM analyst has to beat (FR-49).

It is deterministic: the same figures give the same text. It reads the same four tools as the
analyst and every number it prints is a tool-returned value formatted under the checker's policy
(counts exact, shares as half-up percents, GBP in whole pounds, changes as percents). A claim the
checker would reject is dropped, so the baseline never delivers an unfaithful sentence. Cells
below the cell minimum are left out, and no suppressed label is ever written.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Final

from odyssean.agents.analyst.checker import check_claim
from odyssean.agents.analyst.draft import AnalystDraft, Claim, Paragraph
from odyssean.agents.analyst.ledger import Ledger, to_decimal
from odyssean.agents.analyst.numbers import round_half_up
from odyssean.agents.analyst.run import previous_week
from odyssean.agents.analyst.source import MetricSource
from odyssean.agents.analyst.tools import (
    AnalystTools,
    CompareArgs,
    CompareOut,
    FigureOut,
    GetMetricArgs,
    ListArgs,
)

TOP_ROLE_FAMILIES: Final = 3
SALARY_GROUPS: Final = ("combined", "rolling_combined")
SAFE_LABEL: Final = re.compile(r"^[A-Za-z][A-Za-z _/&+-]{0,40}$")
WITHHELD_NOTE: Final = "Figures from small samples are withheld and are not discussed here."


class BaselineUnavailableError(ValueError):
    """The week has no headline figure to build a commentary from."""


def _percent(value: float, *, decimals: int = 1) -> str:
    return f"{round_half_up(abs(to_decimal(value)), decimals):.{decimals}f}%"


def _share_percent(share: float) -> str:
    return f"{round_half_up(to_decimal(share) * Decimal(100), 1):.1f}%"


def _pounds(value: float) -> str:
    return f"£{round_half_up(to_decimal(value), 0):,.0f}"


def _words(label: str) -> str:
    return label.replace("_", " ")


def _direction(change: CompareOut) -> str | None:
    if change.delta is None or change.pct_change is None:
        return None
    if change.pct_change == 0:
        return "unchanged"
    return "up" if change.delta > 0 else "down"


def _versus(change: CompareOut, prior: str) -> str:
    """'up 15.0% on 2026-W49', 'unchanged on 2026-W49', or '' when there is no comparison."""
    direction = _direction(change)
    if direction is None or change.pct_change is None:
        return ""
    if direction == "unchanged":
        return f", unchanged on {prior}"
    return f", {direction} {_percent(change.pct_change)} on {prior}"


def _cell(tools: AnalystTools, week: str, metric: str, **where: str) -> FigureOut | None:
    found = tools.get_metric(GetMetricArgs(week=week, metric=metric, **where)).cell
    return found if found is not None and not found.suppressed else None


def _compare(tools: AnalystTools, week: str, prior: str, metric: str, **where: str) -> CompareOut:
    out = tools.compare_weeks(CompareArgs(from_week=prior, to_week=week, metric=metric, **where))
    return out if out.found and not out.suppressed else CompareOut(found=False)


def _count_claim(
    tools: AnalystTools, week: str, prior: str, metric: str, noun: str
) -> Claim | None:
    cell = _cell(tools, week, metric)
    if cell is None or cell.n is None:
        return None
    change = _compare(tools, week, prior, metric)
    refs = [cell.ref] + ([change.ref] if change.ref and _versus(change, prior) else [])
    return Claim(text=f"{cell.n} {noun} in {week}{_versus(change, prior)}.", refs=refs)


def _role_claim(tools: AnalystTools, week: str) -> Claim | None:
    listed = tools.list_metrics(
        ListArgs(
            week=week,
            metric="breakdown_cell",
            dimension="role_family",
            order="value_desc",
            limit=16,
        )
    )
    shown = [
        c
        for c in listed.cells
        if not c.suppressed and c.value is not None and c.key and SAFE_LABEL.match(c.key)
    ][:TOP_ROLE_FAMILIES]
    if not shown:
        return None
    parts = [f"{_words(c.key or '')} ({_share_percent(c.value or 0.0)})" for c in shown]
    return Claim(
        text=f"The largest role families were {', '.join(parts)}.", refs=[c.ref for c in shown]
    )


def _salary_claim(tools: AnalystTools, week: str, prior: str) -> Claim | None:
    for group in SALARY_GROUPS:
        where = {"dimension": "group", "key": group}
        cell = _cell(tools, week, "salary_median", **where)
        if cell is None or cell.value is None:
            continue
        change = _compare(tools, week, prior, "salary_median", **where)
        refs = [cell.ref] + ([change.ref] if change.ref and _versus(change, prior) else [])
        return Claim(
            text=f"The median advertised salary was {_pounds(cell.value)}{_versus(change, prior)}.",
            refs=refs,
        )
    return None


def _withheld_claim(source: MetricSource, tools: AnalystTools, week: str) -> Claim | None:
    if any(tools.is_hidden(c) for c in source.cells(week)):
        return Claim(text=WITHHELD_NOTE)
    return None


def template_commentary(source: MetricSource, ledger: Ledger, week: str) -> AnalystDraft:
    """The deterministic commentary for `week`; `ledger` receives every figure it used."""
    tools = AnalystTools(source, ledger)
    prior = previous_week(week)
    headline = _count_claim(tools, week, prior, "open_roles", "roles were open")
    if headline is None:
        raise BaselineUnavailableError(f"no open-roles figure for {week}")
    candidates = [
        [headline, _count_claim(tools, week, prior, "new_postings", "postings were new")],
        [_role_claim(tools, week), _salary_claim(tools, week, prior)],
        [_withheld_claim(source, tools, week)],
    ]
    paragraphs = []
    for group in candidates:
        kept = [c for c in group if c is not None and not check_claim(c, ledger)]
        if kept:
            paragraphs.append(Paragraph(claims=kept))
    return AnalystDraft(week=week, paragraphs=paragraphs)
