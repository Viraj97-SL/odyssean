"""The analyst's four read tools over snapshot figures (FR-42, T-63).

`list_metrics`, `get_metric`, `compare_weeks` and `calc` return numbers with stable reference ids
and record them in the run's `Ledger`. A suppressed cell (flagged, or a count below the cell
minimum) comes back as `suppressed: true` with no value and no count; a comparison involving one
comes back suppressed as a whole, so a delta cannot reveal a hidden side. No tool takes SQL, a
path or a URL.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from odyssean.agents.analyst.calc import CalcError, evaluate
from odyssean.agents.analyst.ledger import Ledger, Quantity, Unit, make_ref, to_decimal
from odyssean.agents.analyst.source import MetricCell, MetricSource
from odyssean.agents.tools import ToolRegistry, make_tool
from odyssean.snapshot.suppression import DEFAULT_MIN_CELL

WEEK_PATTERN: Final = r"^\d{4}-W\d{2}$"
NAME_PATTERN: Final = r"^[a-z][a-z0-9_]{0,63}$"
MAX_LABEL_CHARS: Final = 80
MAX_LIST: Final = 16
SHARE_METRICS: Final = frozenset({"breakdown_cell", "sponsorship_share", "source_postings"})
GBP_PREFIX: Final = "salary_"
PP_METRICS: Final = frozenset({"skill_mover_delta_pp"})
HUNDRED: Final = Decimal(100)


def value_unit(metric: str) -> Unit:
    """The unit of a metric's `value` column."""
    if metric in SHARE_METRICS:
        return "share"
    if metric.startswith(GBP_PREFIX):
        return "gbp"
    if metric in PP_METRICS:
        return "pp"
    return "number"


def _clip(text: str | None) -> str | None:
    return None if text is None else text[:MAX_LABEL_CHARS]


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CellSelector(_Args):
    metric: str = Field(pattern=NAME_PATTERN)
    dimension: str | None = Field(default=None, pattern=NAME_PATTERN)
    key: str | None = Field(default=None, max_length=200)
    dimension2: str | None = Field(default=None, pattern=NAME_PATTERN)
    key2: str | None = Field(default=None, max_length=200)


class ListArgs(_Args):
    week: str | None = Field(default=None, pattern=WEEK_PATTERN)
    metric: str | None = Field(default=None, pattern=NAME_PATTERN)
    dimension: str | None = Field(default=None, pattern=NAME_PATTERN)
    order: Literal["label", "value_desc"] = "label"
    limit: int = Field(default=12, ge=1, le=MAX_LIST)
    offset: int = Field(default=0, ge=0)


class GetMetricArgs(CellSelector):
    week: str = Field(pattern=WEEK_PATTERN)


class CompareArgs(CellSelector):
    from_week: str = Field(pattern=WEEK_PATTERN)
    to_week: str = Field(pattern=WEEK_PATTERN)


class CalcArgs(_Args):
    expression: str = Field(min_length=1, max_length=200)
    kind: Literal["value", "difference", "percentage_change", "ratio"] = "value"
    unit: Unit = "number"


class FigureOut(BaseModel):
    """One cell as the model sees it. `ref` covers the value (`ref.v`) and the count (`ref.n`)."""

    ref: str
    metric: str
    dimension: str | None = None
    key: str | None = None
    dimension2: str | None = None
    key2: str | None = None
    suppressed: bool
    value: float | None = None
    value_unit: Unit | None = None
    n: int | None = None


class ListOut(BaseModel):
    weeks: list[str]
    metrics: list[str]
    total: int
    cells: list[FigureOut]


class GetOut(BaseModel):
    found: bool
    cell: FigureOut | None = None


class CompareOut(BaseModel):
    found: bool
    suppressed: bool = False
    ref: str | None = None
    measure: Literal["value", "n"] | None = None
    from_ref: str | None = None
    to_ref: str | None = None
    from_value: float | None = None
    to_value: float | None = None
    delta: float | None = None
    delta_unit: Unit | None = None
    pct_change: float | None = None


class CalcOut(BaseModel):
    ok: bool
    ref: str | None = None
    value: str | None = None
    error: str | None = None


def _selector_matches(cell: MetricCell, sel: CellSelector) -> bool:
    return (
        cell.metric == sel.metric
        and cell.dimension == sel.dimension
        and cell.key == sel.key
        and cell.dimension2 == sel.dimension2
        and cell.key2 == sel.key2
    )


def _sort_key(cell: MetricCell) -> tuple[str, str, str, str, str]:
    return (
        cell.metric,
        cell.dimension or "",
        cell.key or "",
        cell.dimension2 or "",
        cell.key2 or "",
    )


@dataclass
class AnalystTools:
    """The tool bodies for one run: a source to read and the ledger they write."""

    source: MetricSource
    ledger: Ledger
    min_cell: int = DEFAULT_MIN_CELL

    def _is_hidden(self, cell: MetricCell) -> bool:
        return cell.suppressed or (cell.n is not None and cell.n < self.min_cell)

    def _find(self, week: str, sel: CellSelector) -> MetricCell | None:
        return next((c for c in self.source.cells(week) if _selector_matches(c, sel)), None)

    def _figure(self, cell: MetricCell) -> FigureOut:
        ref = make_ref("r", *cell.identity())
        base = {
            "ref": ref,
            "metric": cell.metric,
            "dimension": cell.dimension,
            "key": _clip(cell.key),
            "dimension2": cell.dimension2,
            "key2": _clip(cell.key2),
        }
        if self._is_hidden(cell):
            self.ledger.withhold(ref, (cell.key, cell.key2))
            return FigureOut(**base, suppressed=True)
        atoms: dict[str, Quantity] = {}
        unit = value_unit(cell.metric)
        if cell.value is not None:
            atoms["v"] = Quantity(to_decimal(cell.value), unit)
        if cell.n is not None:
            atoms["n"] = Quantity(Decimal(cell.n), "count")
        self.ledger.register(ref, atoms)
        return FigureOut(
            **base,
            suppressed=False,
            value=cell.value,
            value_unit=unit if cell.value is not None else None,
            n=cell.n,
        )

    def list_metrics(self, args: ListArgs) -> ListOut:
        weeks = self.source.weeks()
        cells = [] if args.week is None else self.source.cells(args.week)
        names = sorted({c.metric for c in cells})
        chosen = [
            c
            for c in cells
            if (args.metric is None or c.metric == args.metric)
            and (args.dimension is None or c.dimension == args.dimension)
        ]
        if args.order == "value_desc":
            chosen.sort(key=lambda c: (self._is_hidden(c), -(c.value or 0.0), *_sort_key(c)))
        else:
            chosen.sort(key=_sort_key)
        page = chosen[args.offset : args.offset + args.limit]
        return ListOut(
            weeks=weeks[-12:],
            metrics=names,
            total=len(chosen),
            cells=[self._figure(c) for c in page],
        )

    def get_metric(self, args: GetMetricArgs) -> GetOut:
        cell = self._find(args.week, args)
        return GetOut(found=False) if cell is None else GetOut(found=True, cell=self._figure(cell))

    def compare_weeks(self, args: CompareArgs) -> CompareOut:
        before, after = self._find(args.from_week, args), self._find(args.to_week, args)
        if before is None or after is None:
            return CompareOut(found=False)
        figures = (self._figure(before), self._figure(after))
        ref = make_ref("d", args.from_week, args.to_week, *after.identity()[1:])
        if figures[0].suppressed or figures[1].suppressed:
            self.ledger.withhold(ref, (after.key, after.key2))
            return CompareOut(found=True, suppressed=True, ref=ref)
        return self._delta(ref, figures[0], figures[1])

    def _delta(self, ref: str, before: FigureOut, after: FigureOut) -> CompareOut:
        measure: Literal["value", "n"] = (
            "value" if before.value is not None and after.value is not None else "n"
        )
        old, new = _measure(before, measure), _measure(after, measure)
        if old is None or new is None:
            return CompareOut(found=False)
        unit: Unit = "count" if measure == "n" else (before.value_unit or "number")
        diff = new - old
        if unit == "share":
            diff, unit = diff * HUNDRED, "pp"
        pct = None if old == 0 else (new - old) / old * HUNDRED
        atoms = {
            "delta": Quantity(diff, unit, change=True),
            "from": Quantity(old, "count" if measure == "n" else before.value_unit or "number"),
            "to": Quantity(new, "count" if measure == "n" else after.value_unit or "number"),
        }
        if pct is not None:
            atoms["pct"] = Quantity(pct, "percent", change=True)
        self.ledger.register(ref, atoms)
        return CompareOut(
            found=True,
            ref=ref,
            measure=measure,
            from_ref=before.ref,
            to_ref=after.ref,
            from_value=float(old),
            to_value=float(new),
            delta=float(diff),
            delta_unit=unit,
            pct_change=None if pct is None else float(pct),
        )

    def calc(self, args: CalcArgs) -> CalcOut:
        try:
            result = evaluate(args.expression, self.ledger.operands())
        except CalcError as exc:
            return CalcOut(ok=False, error=str(exc)[:120])
        ref = make_ref("c", args.expression, args.kind, args.unit)
        change = args.kind in ("difference", "percentage_change")
        self.ledger.register(ref, {"": Quantity(result, args.unit, change=change)})
        return CalcOut(ok=True, ref=ref, value=format(result.normalize(), "f"))


def _measure(figure: FigureOut, measure: Literal["value", "n"]) -> Decimal | None:
    raw = figure.value if measure == "value" else figure.n
    return None if raw is None else to_decimal(raw)


def build_analyst_registry(tools: AnalystTools) -> ToolRegistry:
    """The four read tools, bound to one run's source and ledger."""
    registry = ToolRegistry()
    registry.register(
        make_tool(
            "list_metrics",
            "List the weeks and metric names, and the cells of one week (optionally one metric).",
            "read",
            ListArgs,
            ListOut,
            tools.list_metrics,
        )
    )
    registry.register(
        make_tool(
            "get_metric",
            "Get one cell of one week by metric, dimension and key. Returns value, n, a ref id.",
            "read",
            GetMetricArgs,
            GetOut,
            tools.get_metric,
        )
    )
    registry.register(
        make_tool(
            "compare_weeks",
            "Compare one cell between two weeks: delta, percentage change and a ref id.",
            "read",
            CompareArgs,
            CompareOut,
            tools.compare_weeks,
        )
    )
    registry.register(
        make_tool(
            "calc",
            "Exact arithmetic over ref ids: + - * / ( ) and %; constants 1, 100, 1000 only.",
            "read",
            CalcArgs,
            CalcOut,
            tools.calc,
        )
    )
    return registry
