"""The frozen analyst regression set and its metrics (FR-46, AC-47).

The set (docs/evals/analyst/) holds synthetic weeks of `snapshot_metric` cells and drafts: faithful
ones, and adversarial ones (wrong number, wrong rounding, invented percentage, wrong direction,
uncited number, suppressed cell cited, figure beside a suppressed label, instruction in a label).
Each case lists the tool calls the model would have made, so the checker sees the same ledger a
real run would. Metrics:
  * raw faithfulness rate: drafts that pass the checker / drafts evaluated (before delivery);
  * unsupported-claim rate: claims with at least one violation / claims;
  * detection rate: adversarial drafts failed with the expected codes / adversarial drafts;
  * cost per issue: total USD of runs / drafts delivered (delivered drafts pass by construction).
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, JsonValue

from odyssean.agents.analyst.baseline import template_commentary
from odyssean.agents.analyst.checker import ViolationCode, check_draft
from odyssean.agents.analyst.draft import AnalystDraft
from odyssean.agents.analyst.ledger import Ledger
from odyssean.agents.analyst.run import AnalystOutcome
from odyssean.agents.analyst.source import MetricCell, StaticMetricSource
from odyssean.agents.analyst.tools import (
    AnalystTools,
    CalcArgs,
    CompareArgs,
    GetMetricArgs,
    ListArgs,
)

WEEKS_FILE: Final = "weeks.jsonl"
CASES_FILE: Final = "cases.jsonl"
MANIFEST_FILE: Final = "manifest.json"
ToolName = Literal["list_metrics", "get_metric", "compare_weeks", "calc"]


class ToolCallSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tool: ToolName
    arguments: dict[str, JsonValue]


class RegressionCase(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    scenario: str
    week: str
    kind: str
    expect: Literal["pass", "fail"]
    expect_codes: list[ViolationCode]
    tool_calls: list[ToolCallSpec]
    draft: AnalystDraft


class KindResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    total: int
    detected: int


class RegressionReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    cases: int
    adversarial: int
    detected: int
    detection_rate: float
    false_positives: int
    by_kind: dict[str, KindResult]
    raw_faithfulness_rate: float
    unsupported_claim_rate: float
    baseline_scenarios: int
    baseline_faithfulness_rate: float
    baseline_unsupported_claim_rate: float
    cost_per_issue_usd: float | None
    misses: list[str]


def load_cells(path: Path) -> dict[str, list[MetricCell]]:
    """Synthetic cells by scenario id."""
    by_scenario: dict[str, list[MetricCell]] = defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        scenario = row.pop("scenario")
        by_scenario[scenario].append(MetricCell.model_validate(row))
    return dict(by_scenario)


def load_cases(path: Path) -> list[RegressionCase]:
    return [
        RegressionCase.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def replay_tool_calls(tools: AnalystTools, calls: Sequence[ToolCallSpec]) -> list[BaseModel]:
    """Run the listed tool calls; their results fill `tools.ledger` like a real run's would."""
    outputs: list[BaseModel] = []
    for call in calls:
        match call.tool:
            case "list_metrics":
                outputs.append(tools.list_metrics(ListArgs.model_validate(call.arguments)))
            case "get_metric":
                outputs.append(tools.get_metric(GetMetricArgs.model_validate(call.arguments)))
            case "compare_weeks":
                outputs.append(tools.compare_weeks(CompareArgs.model_validate(call.arguments)))
            case "calc":
                outputs.append(tools.calc(CalcArgs.model_validate(call.arguments)))
    return outputs


def cost_per_issue(outcomes: Sequence[AnalystOutcome]) -> float | None:
    """Total USD over the runs divided by drafts delivered; None when nothing was delivered."""
    delivered = sum(1 for o in outcomes if o.status == "draft_saved")
    spent = sum(o.run.cost_usd for o in outcomes if o.run is not None)
    return spent / delivered if delivered else None


def _ledger_for(case: RegressionCase, cells: dict[str, list[MetricCell]]) -> Ledger:
    ledger = Ledger()
    replay_tool_calls(
        AnalystTools(StaticMetricSource(cells[case.scenario]), ledger), case.tool_calls
    )
    return ledger


def _baseline_rates(
    cells: dict[str, list[MetricCell]], weeks: dict[str, str]
) -> tuple[float, float]:
    passed = claims = bad = 0
    for scenario, week in sorted(weeks.items()):
        ledger = Ledger()
        report = check_draft(
            template_commentary(StaticMetricSource(cells[scenario]), ledger, week), ledger
        )
        passed += report.passed
        claims += report.claims
        bad += report.claims_with_violations
    return passed / len(weeks), (bad / claims if claims else 0.0)


def evaluate_regression(
    directory: Path, *, outcomes: Sequence[AnalystOutcome] = ()
) -> RegressionReport:
    """Score the checker on every case and the template baseline on every scenario."""
    cells = load_cells(directory / WEEKS_FILE)
    cases = load_cases(directory / CASES_FILE)
    kinds: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    misses: list[str] = []
    passes = claims = bad_claims = false_positives = 0
    for case in cases:
        report = check_draft(case.draft, _ledger_for(case, cells))
        passes += report.passed
        claims += report.claims
        bad_claims += report.claims_with_violations
        found = {v.code for v in report.violations}
        if case.expect == "pass":
            false_positives += not report.passed
            if not report.passed:
                misses.append(f"{case.id}: faithful draft rejected {sorted(found)}")
            continue
        kinds[case.kind][0] += 1
        if not report.passed and set(case.expect_codes) <= found:
            kinds[case.kind][1] += 1
        else:
            misses.append(f"{case.id}: expected {case.expect_codes}, got {sorted(found)}")
    adversarial = sum(total for total, _ in kinds.values())
    detected = sum(hit for _, hit in kinds.values())
    scenario_weeks = {c.scenario: c.week for c in cases}
    base_pass, base_bad = _baseline_rates(cells, scenario_weeks)
    return RegressionReport(
        cases=len(cases),
        adversarial=adversarial,
        detected=detected,
        detection_rate=detected / adversarial if adversarial else 0.0,
        false_positives=false_positives,
        by_kind={k: KindResult(total=t, detected=h) for k, (t, h) in sorted(kinds.items())},
        raw_faithfulness_rate=passes / len(cases),
        unsupported_claim_rate=bad_claims / claims if claims else 0.0,
        baseline_scenarios=len(scenario_weeks),
        baseline_faithfulness_rate=base_pass,
        baseline_unsupported_claim_rate=base_bad,
        cost_per_issue_usd=cost_per_issue(outcomes),
        misses=misses,
    )
