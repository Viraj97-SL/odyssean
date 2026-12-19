"""Freeze the stored EXP runs into committed results files (SPEC-005 FR-15, FR-20, FR-59).

`odyssean eval run` stores every arm run in the local eval store. This writes the latest run of
each arm to `docs/evals/human/<set>/results/<EXP>.json`, the files `eval report` renders and the
preregistration check verifies (each carries its manifest and decision-rule hash). A skipped arm
is frozen with its reason, so a negative or missing result stays visible. EXP-022 has its own
writer (`runtime_report`) and is refused here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

from odyssean.config.settings import Settings
from odyssean.domain.errors import OdysseanError
from odyssean.evals.records import ArmRecord, load_records
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

# The results folder each EXP pre-registers, under docs/evals: the human set it is scored on.
# EXP-019 names `human/pairs`, the CV-job set's name before it became `relevance` on disk.
_AREAS: Final = {
    "EXP-019": "human/relevance",
    "EXP-020": "human/postings",
    "EXP-021": "human/relevance",
    "EXP-023": "agents",
    "EXP-024": "human/postings",
}


class FreezeResultsError(OdysseanError):
    """Nothing to freeze, or an experiment this command does not handle."""


def results_area(experiment: str) -> str:
    """The docs/evals folder holding `experiment`'s results."""
    try:
        return _AREAS[experiment]
    except KeyError:
        known = ", ".join(sorted(_AREAS))
        raise FreezeResultsError(
            f"{experiment}: not frozen by this command (handles {known}; EXP-022 freezes itself)"
        ) from None


def latest_per_arm(records: list[ArmRecord]) -> list[ArmRecord]:
    """The newest record of each arm, by arm name; `records` come oldest first per arm."""
    latest = {r.manifest.arm: r for r in records}
    return [latest[arm] for arm in sorted(latest)]


def results_payload(record: ArmRecord) -> dict[str, Any]:
    """The committed form of one arm run: values, intervals, per-query scores and the manifest."""
    metrics = record.outcome.metrics
    return {
        "experiment": record.manifest.experiment,
        "arm": record.manifest.arm,
        "run_id": record.run_id,
        "status": record.outcome.status,
        "reason": record.outcome.reason,
        "metrics": {m.name: m.value for m in metrics if m.value is not None},
        "intervals": {
            m.name: {"low": m.ci_low, "high": m.ci_high, "n": m.n}
            for m in metrics
            if m.ci_low is not None and m.ci_high is not None
        },
        "per_query": dict(record.outcome.per_query),
        "manifest": record.manifest.model_dump(mode="json"),
    }


def results_document(experiment: str, records: list[ArmRecord]) -> dict[str, Any]:
    """One experiment's committed results: a record per arm and a flat `<arm>.<metric>` map."""
    latest = latest_per_arm(records)
    flat = {
        f"{r.manifest.arm}.{m.name}": m.value
        for r in latest
        for m in r.outcome.metrics
        if m.value is not None
    }
    return {
        "experiment": experiment,
        "metrics": flat,
        "records": [results_payload(r) for r in latest],
    }


def freeze_results(settings: Settings, experiment: str, out_dir: Path) -> Path:
    """Write `<out_dir>/<experiment>.json` from the latest stored run of each arm."""
    engine = ensure_eval_store(settings)
    try:
        migrate_eval_store(engine, settings)
        records = load_records(engine, experiment)
    finally:
        engine.dispose()
    if not records:
        raise FreezeResultsError(f"{experiment}: no stored runs; run `odyssean eval run` first")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{experiment}.json"
    text = json.dumps(results_document(experiment, records), indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path
