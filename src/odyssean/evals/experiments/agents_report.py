"""EXP-023 output: the side-by-side table with intervals, and the pending proposals.

The table lists every arm for every metric (a negative result is never dropped). The proposals
are the new boards the arms accepted, written once each as `pending` for the maintainer; this
module approves nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from pydantic import JsonValue

from odyssean.agents.board_recording import board_key
from odyssean.agents.proposals import EMPLOYER_KIND, ProposalStore
from odyssean.agents.runtime import AgentResult
from odyssean.evals.experiments.agents_discovery_metrics import Verdict
from odyssean.evals.experiments.agents_runs import AGENT, BASELINE, DiscoveryRun
from odyssean.evals.experiments.agents_scenarios import DiscoveryScenario
from odyssean.evals.records import ArmOutcome, MetricValue


def _fmt(metric: MetricValue | None) -> str:
    if metric is None or metric.value is None:
        return "n/a"
    text = f"{metric.value:.3f}"
    if metric.ci_low is not None and metric.ci_high is not None:
        text += f" [{metric.ci_low:.3f}, {metric.ci_high:.3f}]"
    return text


def _headline(outcome: ArmOutcome) -> dict[str, MetricValue]:
    return {m.name: m for m in outcome.metrics if "." not in m.name}


def render_table(title: str, baseline: ArmOutcome, agent: ArmOutcome, verdict: Verdict) -> str:
    """One agent against its baseline: every headline metric, with 95% intervals where known."""
    base, ours = _headline(baseline), _headline(agent)
    names = [n for n in ours if n in base] + [n for n in ours if n not in base]
    lines = [
        f"### {title}",
        "",
        "| Metric | baseline | agent |",
        "|---|---|---|",
        *(f"| {n} | {_fmt(base.get(n))} | {_fmt(ours.get(n))} |" for n in names),
        "",
        f"Verdict by the pre-registered rule: {verdict.label}.",
        *(f"- {k}: {'pass' if ok else 'fail'}" for k, ok in verdict.conditions.items()),
    ]
    return "\n".join(lines)


def _accepted_new(
    runs: Sequence[DiscoveryRun], scenarios: Sequence[DiscoveryScenario]
) -> dict[str, dict[str, JsonValue]]:
    new_ids = {s.scenario_id for s in scenarios if s.kind == "new"}
    boards: dict[str, dict[str, JsonValue]] = {}
    for run in runs:
        if run.scenario_id not in new_ids:
            continue
        for b in run.accepted:
            boards.setdefault(
                board_key(b.ats_vendor, b.board_slug),
                {"name": b.name, "ats_vendor": b.ats_vendor, "board_slug": b.board_slug},
            )
    return boards


def write_proposals(
    store: ProposalStore,
    runs: dict[str, list[DiscoveryRun]],
    scenarios: Sequence[DiscoveryScenario],
) -> dict[str, int]:
    """Pending employer proposals for new boards, one per board, agent first; returns counts."""
    existing = {
        board_key(str(p.payload.get("ats_vendor")), str(p.payload.get("board_slug")))
        for p in store.list_proposals()
        if p.kind == EMPLOYER_KIND
    }
    counts: dict[str, int] = {}
    for arm in (AGENT, BASELINE):
        added = 0
        run_id = f"exp023-{arm}-{uuid.uuid4().hex[:6]}"
        for key, payload in sorted(_accepted_new(runs[arm], scenarios).items()):
            if key in existing:
                continue
            if added == 0:
                store.begin_run(run_id, agent="discovery", runtime=f"exp023-{arm}")
            store.add(run_id, EMPLOYER_KIND, payload)
            existing.add(key)
            added += 1
        if added:
            store.finish_run(AgentResult(run_id=run_id, outcome="completed", final={"exp": "023"}))
        counts[arm] = added
    return counts
