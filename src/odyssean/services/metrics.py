"""Evaluation actions: match, cv-parse, pii and fairness harnesses (FR-27, FR-33, FR-34, C70).

One function per `odyssean metrics` subcommand, called by the CLI now and by the UI later. Each
loads its committed baseline (when there is one), runs the harness on the synthetic sets under a
golden-set directory and returns the report with the gate verdict. Nothing here touches the
user's CV store or the network.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ValidationError

from odyssean.domain.errors import OdysseanError
from odyssean.metrics.cv_parse_eval import GATED as CV_PARSE_GATED
from odyssean.metrics.cv_parse_eval import CvParseReport, run_cv_parse_eval
from odyssean.metrics.match_eval import (
    GateBaseline,
    GateResult,
    MatchEvalReport,
    run_match_eval,
)
from odyssean.metrics.pii_eval import GATED as PII_GATED
from odyssean.metrics.pii_eval import PiiReport, run_pii_eval
from odyssean.metrics.regression import (
    Baseline,
    Regression,
    TemplateScores,
    baseline_from,
)

DEFAULT_GOLDEN: Final = "docs/evals"
BASELINE_NAME: Final = "baseline.json"


class MetricsInputError(OdysseanError):
    """A harness input is missing or invalid (a bad golden directory or baseline file)."""


def golden_root(golden: str | None) -> Path:
    root = Path(golden or DEFAULT_GOLDEN)
    if not root.is_dir():
        raise MetricsInputError(f"golden-set directory not found: {root.name}")
    return root


def load_baseline[M: BaseModel](path: Path, model: type[M], *, required: bool) -> M | None:
    """The committed baseline at `path` as `model`; `None` when absent and not `required`."""
    if not path.is_file():
        if required:
            raise MetricsInputError(f"baseline file not found: {path.name}")
        return None
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except (ValidationError, OSError) as exc:
        raise MetricsInputError(f"baseline file is not valid: {path.name}") from exc


@dataclass(frozen=True)
class MatchMetrics:
    report: MatchEvalReport
    gate: GateResult | None

    @property
    def passed(self) -> bool:
        return self.gate is None or self.gate.passed

    def render(self) -> str:
        return self.report.render(self.gate)


def write_baseline(path: Path, baseline: BaseModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(baseline.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")


def match_metrics(
    golden: str | None,
    *,
    seed: int,
    resamples: int,
    baseline: str | None,
    update_baseline: bool = False,
) -> MatchMetrics:
    """Run `metrics match`; the gate reads `baseline` or `<golden>/match/baseline.json`.

    With `update_baseline` the current nDCG@10 is written there instead and nothing gates.
    """
    root = golden_root(golden)
    path = Path(baseline) if baseline else root / "match" / BASELINE_NAME
    report = run_match_eval(root, seed=seed, resamples=resamples)
    if update_baseline:
        value = next(m.value for m in report.metrics if m.name == "ndcg@10")
        write_baseline(path, GateBaseline(ndcg_at_10=round(value, 4)))
        return MatchMetrics(report, None)
    committed = load_baseline(path, GateBaseline, required=baseline is not None)
    return MatchMetrics(report, report.check(committed) if committed else None)


@dataclass(frozen=True)
class StageMetrics:
    """A per-template harness result: its text and the regressions against the baseline."""

    text: str
    failures: list[Regression]

    @property
    def passed(self) -> bool:
        return not self.failures


def _stage(
    root: Path,
    stage: str,
    baseline: str | None,
    update: bool,
    templates: dict[str, TemplateScores],
    gated: tuple[str, ...],
) -> Baseline | None:
    """The baseline to gate on; with `update` the current numbers are written and nothing gates."""
    path = Path(baseline) if baseline else root / stage / BASELINE_NAME
    if update:
        write_baseline(path, baseline_from({**templates}, gated))
        return None
    return load_baseline(path, Baseline, required=baseline is not None)


def cv_parse_metrics(
    golden: str | None, *, baseline: str | None, update_baseline: bool = False
) -> StageMetrics:
    """Run `metrics cv-parse` on the synthetic CVs (FR-34)."""
    root = golden_root(golden)
    try:
        report: CvParseReport = run_cv_parse_eval(root)
    except FileNotFoundError as exc:
        raise MetricsInputError(str(exc)) from exc
    committed = _stage(
        root, "cv_parse", baseline, update_baseline,
        {**report.templates, "overall": report.overall}, CV_PARSE_GATED,
    )  # fmt: skip
    failures = report.check(committed) if committed else []
    return StageMetrics(report.render(failures if committed else None), failures)


def pii_metrics(
    golden: str | None, *, baseline: str | None, update_baseline: bool = False
) -> StageMetrics:
    """Run `metrics pii` on the synthetic PII set with the pattern redactor (FR-34)."""
    root = golden_root(golden)
    try:
        report: PiiReport = run_pii_eval(root)
    except FileNotFoundError as exc:
        raise MetricsInputError(str(exc)) from exc
    committed = _stage(
        root, "pii", baseline, update_baseline,
        {**report.templates, "overall": report.overall}, PII_GATED,
    )  # fmt: skip
    failures = report.check(committed) if committed else []
    return StageMetrics(report.render(failures if committed else None), failures)
