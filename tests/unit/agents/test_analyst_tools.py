"""FR-42, T-63: analyst tools read only snapshot_metric figures, expose reference ids, never reveal
a suppressed cell, and `calc` is exact safe arithmetic over tool-returned values."""

import json
from decimal import Decimal

import pytest

from analyst_helpers import PREV, WEEK, make_tools
from odyssean.agents.analyst.calc import CalcError, evaluate
from odyssean.agents.analyst.ledger import Ledger
from odyssean.agents.analyst.source import StaticMetricSource
from odyssean.agents.analyst.tools import (
    AnalystTools,
    CalcArgs,
    CompareArgs,
    GetMetricArgs,
    ListArgs,
    build_analyst_registry,
)
from odyssean.agents.tools import ToolExecutor


def test_no_suppressed_values_exact_calc() -> None:
    """FR-42 / AC-43: nothing suppressed leaks, every figure has a ref id, calc is exact."""
    tools = make_tools()
    hidden = tools.get_metric(
        GetMetricArgs(
            week=WEEK, metric="breakdown_cell", dimension="role_family", key="quant_researcher"
        )
    )
    assert hidden.cell is not None
    assert hidden.cell.suppressed is True
    assert hidden.cell.value is None
    assert hidden.cell.n is None
    listed = tools.list_metrics(ListArgs(week=WEEK, metric="breakdown_cell"))
    suppressed = [c for c in listed.cells if c.suppressed]
    assert len(suppressed) == 1
    dumped = json.dumps(listed.model_dump(mode="json"))
    assert '"suppressed": true' in dumped
    assert all(c.value is None and c.n is None for c in suppressed)

    visible = tools.get_metric(GetMetricArgs(week=WEEK, metric="open_roles"))
    assert visible.cell is not None
    assert visible.cell.n == 460
    assert visible.cell.ref.startswith("r_")
    again = make_tools().get_metric(GetMetricArgs(week=WEEK, metric="open_roles"))
    assert again.cell is not None
    assert again.cell.ref == visible.cell.ref  # stable across runs

    exact = tools.calc(CalcArgs(expression="(r_AAA.n - r_BBB.n) / r_BBB.n * 100"))
    assert exact.ok is False  # unknown refs are refused, never guessed

    ref = visible.cell.ref
    prev = tools.get_metric(GetMetricArgs(week=PREV, metric="open_roles"))
    assert prev.cell is not None
    ratio = tools.calc(CalcArgs(expression=f"{ref}.n / {prev.cell.ref}.n"))
    assert ratio.ok
    assert ratio.value is not None
    assert Decimal(ratio.value) == Decimal("1.15")  # 460 / 400, exactly (no float residue)
    floats = {"r_a.v": Decimal("0.1"), "r_b.v": Decimal("0.2")}
    assert evaluate("r_a.v + r_b.v", floats) == Decimal("0.3")


def test_compare_weeks_returns_signed_delta_and_hides_suppressed_pairs() -> None:
    """FR-42, FR-44: a delta needs both weeks visible; one hidden side hides the whole pair."""
    tools = make_tools()
    out = tools.compare_weeks(CompareArgs(from_week=PREV, to_week=WEEK, metric="open_roles"))
    assert out.found
    assert not out.suppressed
    assert out.delta == 60
    assert out.pct_change == pytest.approx(15.0)
    assert out.ref is not None
    assert out.ref.startswith("d_")
    pair = tools.compare_weeks(
        CompareArgs(
            from_week=PREV,
            to_week=WEEK,
            metric="breakdown_cell",
            dimension="role_family",
            key="quant_researcher",
        )
    )
    assert pair.suppressed is True
    assert pair.delta is None
    assert pair.pct_change is None
    assert pair.from_value is None
    assert pair.to_value is None


def test_share_delta_is_in_percentage_points() -> None:
    """FR-43 units: a share difference is reported in percentage points."""
    out = make_tools().compare_weeks(
        CompareArgs(
            from_week=PREV,
            to_week=WEEK,
            metric="breakdown_cell",
            dimension="role_family",
            key="ml_engineer",
        )
    )
    assert out.delta_unit == "pp"
    assert out.delta == pytest.approx(2.34)


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os')",
        "1 + 2; 3",
        "open_roles + 1",
        "7 * 3",
        "(((((((((((((((((((((((1)))))))))))))))))))))))",
        "1 / 0",
        "",
        "2 ** 8",
    ],
)
def test_calc_refuses_anything_but_safe_arithmetic(expression: str) -> None:
    """FR-42: no eval; only + - * / ( ) %, refs, and the constants 1, 100 and 1000."""
    with pytest.raises(CalcError):
        evaluate(expression, {})


def test_calc_supports_percentages_and_constants() -> None:
    """FR-42: percentage change and ratio over referenced values, with `%` as /100."""
    values = {"r_a.n": Decimal(400), "r_b.n": Decimal(460)}
    assert evaluate("(r_b.n - r_a.n) / r_a.n * 100", values) == Decimal(15)
    assert evaluate("r_p.v%", {"r_p.v": Decimal(12)}) == Decimal("0.12")
    assert evaluate("r_a.n / r_b.n", values) == Decimal(
        "0.8695652173913043478260869565217391304348"
    )


async def test_registry_enforces_read_effect_and_allowlist() -> None:
    """FR-42: four read tools, no SQL, file or network tool; the executor holds the allowlist."""
    tools = make_tools()
    registry = build_analyst_registry(tools)
    assert registry.names() == {"list_metrics", "get_metric", "compare_weeks", "calc"}
    for name in registry.names():
        tool = registry.get(name)
        assert tool is not None
        assert tool.effect == "read"
    executor = ToolExecutor(registry, {"get_metric"})
    refused = await executor.execute("calc", {"expression": "1 + 1"})
    assert refused.status == "refused"
    ok = await executor.execute("get_metric", {"week": WEEK, "metric": "open_roles"})
    assert ok.status == "ok"
    bad = await executor.execute("get_metric", {"week": "not-a-week", "metric": "open_roles"})
    assert bad.status == "refused"


def test_static_source_defends_against_leaky_rows() -> None:
    """T-63: a suppressed row that still carries a value is stripped at the source boundary."""
    from analyst_helpers import cell

    leaky = cell(WEEK, "open_roles", n=5).model_copy(update={"suppressed": True})
    source = StaticMetricSource([leaky])
    tools = AnalystTools(source, Ledger())
    out = tools.get_metric(GetMetricArgs(week=WEEK, metric="open_roles"))
    assert out.cell is not None
    assert out.cell.suppressed
    assert out.cell.n is None
    assert out.cell.value is None
