"""Export aggregate AI figures from the local eval store to the `ai_metric` table (FR-53).

The eval store is a local SQLite file, so a dashboard on PostgreSQL cannot read `llm_call` or
`eval_result` directly. This copies only sums, counts and agreement values, keyed by day and
model or arm. No prompt, response, posting or CV text is ever read, so none can be exported. A
re-export replaces the previous rows of the managed metrics, so it is idempotent.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Final

from sqlalchemy import Engine, delete, insert, select

from odyssean.storage.eval_tables import eval_result, eval_run, llm_call
from odyssean.storage.tables import ai_metric

METRIC_LLM_COST: Final = "llm_cost_usd"
METRIC_LLM_CALLS: Final = "llm_calls"
METRIC_JUDGE_KAPPA: Final = "judge_kappa"
MANAGED_METRICS: Final = (METRIC_LLM_COST, METRIC_LLM_CALLS, METRIC_JUDGE_KAPPA)
JUDGE_EXPERIMENT: Final = "EXP-021"
KAPPA_RESULT: Final = "kappa"


@dataclass(frozen=True)
class MetricRow:
    metric: str
    day: date
    dimension: str
    value: float
    n: int


def collect_llm_rows(eval_engine: Engine) -> list[MetricRow]:
    """Cost and call count per day and model, from `llm_call` (ids and numbers only)."""
    cost: dict[tuple[date, str], float] = defaultdict(float)
    calls: dict[tuple[date, str], int] = defaultdict(int)
    with eval_engine.connect() as conn:
        for model, usd, created in conn.execute(
            select(llm_call.c.model, llm_call.c.cost_usd, llm_call.c.created_at)
        ):
            key = (created.date(), model)
            cost[key] += usd
            calls[key] += 1
    rows = [MetricRow(METRIC_LLM_COST, d, m, v, calls[(d, m)]) for (d, m), v in cost.items()]
    rows += [MetricRow(METRIC_LLM_CALLS, d, m, float(c), c) for (d, m), c in calls.items()]
    return rows


def collect_judge_rows(eval_engine: Engine) -> list[MetricRow]:
    """The judge's kappa per arm and day; the latest run of an arm on a day wins."""
    latest: dict[tuple[date, str], tuple[datetime, float, int]] = {}
    query = (
        select(eval_run.c.arm, eval_run.c.created_at, eval_result.c.value, eval_result.c.n)
        .join(eval_result, eval_result.c.run_id == eval_run.c.run_id)
        .where(
            eval_run.c.experiment == JUDGE_EXPERIMENT,
            eval_run.c.status == "ok",
            eval_result.c.metric == KAPPA_RESULT,
            eval_result.c.value.is_not(None),
        )
    )
    with eval_engine.connect() as conn:
        for arm, created, value, n in conn.execute(query):
            key = (created.date(), arm)
            if key not in latest or created >= latest[key][0]:
                latest[key] = (created, value, n)
    return [MetricRow(METRIC_JUDGE_KAPPA, d, a, v, n) for (d, a), (_, v, n) in latest.items()]


def export_metrics(eval_engine: Engine, target: Engine, *, now: datetime | None = None) -> int:
    """Replace the managed `ai_metric` rows in `target`; return how many rows were written."""
    stamp = now or datetime.now(UTC)
    rows = collect_llm_rows(eval_engine) + collect_judge_rows(eval_engine)
    with target.begin() as conn:
        conn.execute(delete(ai_metric).where(ai_metric.c.metric.in_(MANAGED_METRICS)))
        if rows:
            conn.execute(
                insert(ai_metric),
                [
                    {
                        "metric": r.metric,
                        "day": r.day,
                        "dimension": r.dimension,
                        "value": r.value,
                        "n": r.n,
                        "exported_at": stamp,
                    }
                    for r in rows
                ],
            )
    return len(rows)
