"""EXP-022 results: the frozen results file per arm, and the table with the verdict.

The file `<evals_root>/agents/results/EXP-022-<arm>.json` carries the manifest (with the
decision-rule hash) and numeric `metrics`, so `odyssean eval report` lists it and the
pre-registration check can verify the rule. Both arms appear in the table for every metric.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

from odyssean.evals.experiments.runtime_decision import ARM_A, ARM_B, RuntimeVerdict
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


def results_payload(record: ArmRecord) -> dict[str, Any]:
    """What is frozen for one arm: manifest, numeric metrics, per-scenario pass^3, trigger."""
    return {
        "experiment": record.manifest.experiment,
        "arm": record.manifest.arm,
        "run_id": record.run_id,
        "manifest": record.manifest.model_dump(mode="json"),
        "metrics": {m.name: m.value for m in record.outcome.metrics if m.value is not None},
        "per_scenario_pass_pow_3": record.outcome.per_query,
        "langgraph_trigger_scenario": None,  # no scenario needs control flow the loop lacks
    }


def write_results(evals_root: Path, record: ArmRecord) -> Path:
    path = evals_root / RESULTS_DIR / f"{record.manifest.experiment}-{record.manifest.arm}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(results_payload(record), indent=2, sort_keys=True) + "\n"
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


def render_table(records: list[ArmRecord], verdict: RuntimeVerdict) -> str:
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
    return "\n".join(lines)
