"""The baseline metrics harness: stages 1 to 6 and 12 metrics (FR-34, AC-34, T74).

`run_baseline` loads the sanity and frozen silver sets under a golden root, scores the rule-based
pipeline on them, and returns a `BaselineReport` that pins its inputs (dataset snapshot ids, seed,
config hash, command). Nothing in the report depends on the wall clock except the timing metrics,
which are flagged `volatile`; `report_fingerprint` leaves their values out, so two runs with the
same seed have the same fingerprint (and, with a fixed clock, byte-identical JSON).

Metrics, by stage: 1 coverage; 2 fetch success, freshness lag, cost per 1k jobs; 3 schema-valid
%, field completeness; 4 pair F1, B-cubed F1; 5 enrichment field F1, salary MAE; 6 reprocess
time, query p95. A metric whose labelled input does not exist yet is `no_data` with a reason.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict, ValidationError

import atalanta
from atalanta.config.settings import Settings
from atalanta.enrich.job import ENRICHMENT_VERSION
from atalanta.metrics import functions as fn
from atalanta.metrics.baseline_models import (
    SILVER_STATEMENT,
    BaselineReport,
    DatasetInfo,
    MetricResult,
    Pinned,
)
from atalanta.metrics.baseline_render import render_markdown
from atalanta.metrics.datasets import LoadedSets, load_sets, snapshot_id
from atalanta.metrics.replay import Clock, ReplayResult, run_replay
from atalanta.metrics.sanity_accuracy import SanityAnswers, accuracy_by_labeller, truth_by_task
from atalanta.metrics.stage_metrics import evaluate_attributes, evaluate_dedup

__all__ = [
    "METRIC_IDS",
    "BaselineReport",
    "render_markdown",
    "report_fingerprint",
    "run_baseline",
]

CANARY_PATH: Final = "acquire/canary.json"
REPLAY_STAGE: Final = "attributes"
SKILLS_STAGE: Final = "skills"
DEDUP_STAGE: Final = "dedup"
P95: Final = 95
METRIC_IDS: Final = (
    "s1.coverage",
    "s2.fetch_success",
    "s2.freshness_lag_hours",
    "s2.cost_per_1k",
    "s3.schema_valid",
    "s3.completeness",
    "s4.pair_f1",
    "s4.bcubed_f1",
    "s5.field_f1",
    "s5.salary_mae",
    "s6.reprocess_seconds",
    "s6.query_p95_ms",
)
_NAMES: Final = {
    "s1.coverage": (1, "Source coverage", "ratio"),
    "s2.fetch_success": (2, "Fetch success", "ratio"),
    "s2.freshness_lag_hours": (2, "Freshness lag (median)", "hours"),
    "s2.cost_per_1k": (2, "LLM cost per 1k jobs", "USD"),
    "s3.schema_valid": (3, "Schema-valid postings", "ratio"),
    "s3.completeness": (3, "Field completeness (mean)", "ratio"),
    "s4.pair_f1": (4, "Dedup pairwise F1", "ratio"),
    "s4.bcubed_f1": (4, "Dedup B-cubed F1", "ratio"),
    "s5.field_f1": (5, "Enrichment field macro-F1 (mean)", "ratio"),
    "s5.salary_mae": (5, "Annual salary midpoint MAE", "GBP"),
    "s6.reprocess_seconds": (6, "Reprocess time (raw to curated)", "seconds"),
    "s6.query_p95_ms": (6, "Query latency p95", "ms"),
}


class _CanarySource(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str
    attempted: int
    ok: int
    lag_hours: list[float] = []


class _Canary(BaseModel):
    """Recorded fetch history (stage 2 has no labelled set): `docs/evals/acquire/canary.json`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sources: list[_CanarySource]


def _no_data(ident: str, reason: str) -> MetricResult:
    stage, name, unit = _NAMES[ident]
    return MetricResult(
        id=ident, stage=stage, name=name, unit=unit, value=None, status="no_data", reason=reason
    )


def _replay_metric(
    ident: str, data: DatasetInfo, value: float | None, **extra: object
) -> MetricResult:
    stage, name, unit = _NAMES[ident]
    return MetricResult(
        id=ident,
        stage=stage,
        name=name,
        unit=unit,
        value=fn.rounded(value),
        dataset=data.snapshot_id,
        dataset_kind="replay",
        **extra,
    )


def _replay_results(info: DatasetInfo, replay: ReplayResult) -> list[MetricResult]:
    completeness = {k: fn.rounded(v) for k, v in replay.completeness.items()}
    defined = [v for v in replay.completeness.values() if v is not None]
    p95 = fn.percentile(replay.query_ms, P95)
    return [
        _replay_metric(
            "s1.coverage",
            info,
            fn.coverage(set(replay.expected_ids), set(replay.found_ids)),
            n=len(replay.expected_ids),
            detail={"basis": "replay of the labelled sample through normalise and dedup"},
        ),
        _replay_metric(
            "s2.cost_per_1k",
            info,
            fn.cost_per_1k(0.0, replay.jobs),
            n=replay.jobs,
            detail={"llm_calls": 0, "basis": "rule-based baseline makes no LLM call (FR-47)"},
        ),
        _replay_metric(
            "s3.schema_valid",
            info,
            fn.schema_valid_rate(replay.jobs, replay.postings),
            n=replay.postings,
            detail={"malformed_injected": replay.postings - len(replay.expected_ids)},
        ),
        _replay_metric(
            "s3.completeness",
            info,
            sum(defined) / len(defined) if defined else None,
            n=replay.jobs,
            detail=dict(completeness),
        ),
        _replay_metric(
            "s6.reprocess_seconds", info, replay.reprocess_seconds, n=replay.jobs, volatile=True
        ),
        _replay_metric("s6.query_p95_ms", info, p95, n=len(replay.query_ms), volatile=True),
    ]


def _canary_results(root: Path) -> list[MetricResult]:
    path = root / CANARY_PATH
    reason = f"no canary fetch history at {CANARY_PATH}"
    if not path.is_file():
        return [_no_data("s2.fetch_success", reason), _no_data("s2.freshness_lag_hours", reason)]
    content = path.read_bytes()
    try:
        canary = _Canary.model_validate_json(content)
    except ValidationError:
        bad = f"{CANARY_PATH} is not valid canary history"
        return [_no_data("s2.fetch_success", bad), _no_data("s2.freshness_lag_hours", bad)]
    snap = snapshot_id([(CANARY_PATH, content)])
    lags = [x for s in canary.sources for x in s.lag_hours]
    results: list[tuple[str, float | None, int]] = [
        (
            "s2.fetch_success",
            fn.fetch_success(
                sum(s.ok for s in canary.sources), sum(s.attempted for s in canary.sources)
            ),
            sum(s.attempted for s in canary.sources),
        ),
        ("s2.freshness_lag_hours", fn.freshness_lag_hours(lags), len(lags)),
    ]
    out: list[MetricResult] = []
    for ident, value, n in results:
        stage, name, unit = _NAMES[ident]
        out.append(
            MetricResult(
                id=ident,
                stage=stage,
                name=name,
                unit=unit,
                value=fn.rounded(value),
                n=n,
                dataset=snap,
                dataset_kind="canary",
                status="measured" if value is not None else "no_data",
                reason=None if value is not None else "canary history has no observations",
            )
        )
    return out


def _labelled_results(sets: LoadedSets, settings: Settings, seed: int) -> list[MetricResult]:
    results: list[MetricResult] = []
    for kind in ("silver", "sanity"):
        pairs = sets.find(DEDUP_STAGE, kind)
        if pairs is not None:
            results += evaluate_dedup(pairs, settings.dedup, seed)
        attributes = sets.find(REPLAY_STAGE, kind)
        if attributes is not None:
            results += evaluate_attributes(attributes, seed, sets.find(SKILLS_STAGE, kind))
    return results


def _missing_results(have: set[str]) -> list[MetricResult]:
    reasons = {
        "s1": "no labelled sample to replay",
        "s2": "no labelled sample to replay",
        "s3": "no labelled sample to replay",
        "s4": f"no {DEDUP_STAGE} golden or sanity set",
        "s5": f"no {REPLAY_STAGE} golden or sanity set",
        "s6": "no labelled sample to replay",
    }
    return [_no_data(i, reasons[i[:2]]) for i in METRIC_IDS if i not in have]


def _config_hash(settings: Settings) -> str:
    relevant = {
        "dedup": settings.dedup.model_dump(mode="json"),
        "salary": settings.salary.model_dump(mode="json"),
        "description_max_chars": settings.description_max_chars,
        "enrichment_version": ENRICHMENT_VERSION,
    }
    return hashlib.sha256(json.dumps(relevant, sort_keys=True).encode()).hexdigest()


def run_baseline(
    root: Path,
    *,
    seed: int,
    command: str,
    clock: Clock = time.perf_counter,
    settings: Settings | None = None,
    sanity_answers: SanityAnswers | None = None,
) -> BaselineReport:
    """Score the baseline configuration on the sets under `root` (raises if `root` is missing)."""
    settings = settings or Settings(_env_file=None)
    sets = load_sets(root)
    metrics = [*_labelled_results(sets, settings, seed), *_canary_results(root)]
    replay_set = sets.find(REPLAY_STAGE, "sanity")
    if replay_set is not None:
        metrics += _replay_results(
            replay_set.info, run_replay(list(replay_set.items), settings, clock)
        )
    metrics += _missing_results({m.id for m in metrics})
    order = {ident: i for i, ident in enumerate(METRIC_IDS)}
    metrics.sort(key=lambda m: (order[m.id], m.dataset_kind))
    sanity = [s for s in sets.sets if s.kind == "sanity"]
    accuracy = accuracy_by_labeller(truth_by_task(sanity), sanity_answers or {})
    pinned = Pinned(
        seed=seed,
        config_hash=_config_hash(settings),
        command=command,
        code_version=atalanta.__version__,
        enrichment_version=ENRICHMENT_VERSION,
        datasets=[s.info for s in sets.sets],
    )
    notes = [SILVER_STATEMENT, *sets.notes]
    return BaselineReport(
        pinned=pinned,
        metrics=metrics,
        agreement=list(sets.agreement),
        sanity_accuracy=accuracy,
        notes=notes,
    )


def report_fingerprint(report: BaselineReport) -> str:
    """SHA-256 of the report with wall-clock timing values blanked: equal for equal inputs."""
    stable = report.model_copy(
        update={
            "metrics": [
                m.model_copy(update={"value": None, "ci95": None, "detail": {}})
                if m.volatile
                else m
                for m in report.metrics
            ]
        }
    )
    return hashlib.sha256(stable.model_dump_json().encode()).hexdigest()
