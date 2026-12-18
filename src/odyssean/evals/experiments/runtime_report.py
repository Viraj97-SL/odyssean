"""EXP-022 results: the frozen results file per arm, and the table with the verdict.

The file `<evals_root>/agents/results/EXP-022-<arm>.json` carries the manifest (with the
decision-rule hash) and numeric `metrics`, so `odyssean eval report` lists it and the
pre-registration check can verify the rule. Both arms appear in the table for every metric.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

from odyssean.evals.experiments.runtime_decision import (
    ARM_A,
    ARM_B,
    RuntimeVerdict,
    keys_digest,
)
from odyssean.evals.experiments.runtime_trials import Usage, UsageTally
from odyssean.evals.records import ArmRecord

RESULTS_DIR: Final = Path("agents") / "results"
TABLE_METRICS: Final = (
    "conformance_passed",
    "scenarios",
    "pass_at_1",
    "pass_at_3",
    "pass_at_5",
    "pass_pow_1",
    "pass_pow_3",
    "pass_pow_5",
    "trace_completeness",
    "code_lines",
    "import_ms_median",
    "added_packages",
    "install_mib",
    "cap_enforced",
)


LIVE_BASIS: Final = "spent in this run: summed from the live provider responses"
REPLAY_BASIS: Final = "recorded cost of the recordings used; nothing was spent in this run"


def _usage_dict(usage: Usage) -> dict[str, Any]:
    return {
        "llm_calls": usage.llm_calls,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cost_usd": round(usage.cost_usd, 6),
    }


def spend_payload(mode: str, tally: UsageTally) -> dict[str, Any]:
    """Actual spend in record mode; the recordings' stored cost, labelled as such, in replay."""
    if mode == "record":
        return {
            **_usage_dict(tally.live),
            "basis": LIVE_BASIS,
            "replayed_from_recordings": _usage_dict(tally.recorded),
        }
    return {**_usage_dict(tally.recorded), "basis": REPLAY_BASIS}


def spend_line(arm: str, spend: dict[str, Any]) -> str:
    return (
        f"{arm}: {spend['llm_calls']} llm call(s), {spend['input_tokens']} input / "
        f"{spend['output_tokens']} output tokens, ${spend['cost_usd']:.4f} ({spend['basis']})"
    )


def recordings_payload(keys: frozenset[str]) -> dict[str, Any]:
    return {"count": len(keys), "sha256": keys_digest(keys)}


def results_payload(
    record: ArmRecord,
    spend: dict[str, Any] | None = None,
    keys: frozenset[str] | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """What is frozen for one arm: manifest, numeric metrics, per-scenario pass^3, trigger."""
    return {
        "spend": spend,
        "recordings_note": note,
        "recording_keys": None if keys is None else recordings_payload(keys),
        "experiment": record.manifest.experiment,
        "arm": record.manifest.arm,
        "run_id": record.run_id,
        "manifest": record.manifest.model_dump(mode="json"),
        "metrics": {m.name: m.value for m in record.outcome.metrics if m.value is not None},
        "per_scenario_pass_pow_3": record.outcome.per_query,
        "langgraph_trigger_scenario": None,  # no scenario needs control flow the loop lacks
    }


def write_results(
    evals_root: Path,
    record: ArmRecord,
    spend: dict[str, Any] | None = None,
    keys: frozenset[str] | None = None,
    note: str | None = None,
) -> Path:
    path = evals_root / RESULTS_DIR / f"{record.manifest.experiment}-{record.manifest.arm}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(results_payload(record, spend, keys, note), indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def _cell(record: ArmRecord | None, name: str) -> str:
    if record is None:
        return "not run"
    for metric in record.outcome.metrics:
        if metric.name == name and metric.value is not None:
            suffix = f"/{metric.n}" if name == "conformance_passed" else ""
            return f"{metric.value:.3f}".rstrip("0").rstrip(".") + suffix
    return "n/a"


def render_table(
    records: list[ArmRecord],
    verdict: RuntimeVerdict,
    spends: dict[str, dict[str, Any]] | None = None,
    note: str | None = None,
) -> str:
    by_arm = {r.manifest.arm: r for r in records}
    lines = [
        "| Metric | hand-written | pydantic-ai |",
        "|---|---|---|",
        *(
            f"| {name} | {_cell(by_arm.get(ARM_A), name)} | {_cell(by_arm.get(ARM_B), name)} |"
            for name in TABLE_METRICS
        ),
        "",
        f"Decision (pre-registered rule): default stays `{verdict.default}`."
        if not verdict.replaces_default
        else "Decision (pre-registered rule): pydantic-ai meets every condition (see ADR-0014).",
    ]
    lines += [f"- {k}: {'pass' if ok else 'fail'}" for k, ok in verdict.conditions.items()]
    lines += [f"- note: {n}" for n in verdict.notes]
    if note:
        lines += ["", f"Recordings: {note}."]
    if spends:
        lines += ["Spend:", *(f"- {spend_line(arm, s)}" for arm, s in spends.items())]
    return "\n".join(lines)
