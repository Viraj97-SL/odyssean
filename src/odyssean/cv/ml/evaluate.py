"""Leave-one-family-out evaluation of the ML arms against the rules (EXP-018).

For each held-out generator family the models are trained on every other family and the family's
CVs are parsed by the real rule parser with the arm's hooks installed; the same CVs are parsed
with no hooks for the baseline (A0), so every comparison is on identical test splits and the
same scoring code as `metrics cv-parse` (`odyssean.metrics.cv_parse_eval`). Scores are kept per
CV so intervals can be bootstrapped over CVs.
"""

from __future__ import annotations

import random
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Final

from odyssean.cv.hooks import use_hooks
from odyssean.cv.ml.crf_model import HeaderTagger, header_examples, train_crf
from odyssean.cv.ml.dataset import DocRecord
from odyssean.cv.ml.line_model import LearnerKind, LineModel, train_line_model
from odyssean.cv.ml.runtime import MlHooks, context_from_features
from odyssean.cv.ml.stats import (
    BOOTSTRAP_SEED,
    DEFAULT_RESAMPLES,
    HIGH_Q,
    LOW_Q,
    bootstrap_ci,
    paired_bootstrap_ci,
    percentile,
)
from odyssean.cv.parse import parse_cv_text
from odyssean.metrics.cv_parse_eval import _Counts, _norm, _score_cv  # same scoring as the gate
from odyssean.metrics.functions import prf
from odyssean.profile.models import CandidateProfile

METRICS: Final = (
    "field_accuracy", "skills_f1", "roles_f1", "education_f1", "hallucination_rate",
    "omission_rate", "name_accuracy",
)  # fmt: skip
LOWER_IS_BETTER: Final = frozenset({"hallucination_rate", "omission_rate"})


@dataclass(frozen=True)
class Arm:
    """Which parts of the ML stack an arm switches on."""

    name: str
    lines: LearnerKind | None = None
    crf: bool = False
    ner: str | None = None  # None, "ner" or "union"
    heading_mode: str = "override"  # "add" never removes a heading the rules found
    veto: bool = True  # may the line classifier reject a dated line as a role header


ARMS: Final = (
    Arm("A0 rules"),
    Arm("A1 lines override (logreg)", lines="logreg"),
    Arm("A1a lines add-only (logreg)", lines="logreg", heading_mode="add", veto=False),
    Arm("A1g lines override (gboost)", lines="gboost"),
    Arm("A2 crf header", crf=True),
    Arm("A3 ner name (alone)", ner="ner"),
    Arm("A3u rules+ner name", ner="union"),
    Arm("A4a lines add + crf + rules+ner", lines="logreg", crf=True, ner="union",
        heading_mode="add", veto=False),
    Arm("A4b lines override + crf + rules+ner", lines="logreg", crf=True, ner="union"),
    Arm("A4c lines add + rules+ner", lines="logreg", ner="union", heading_mode="add", veto=False),
)  # fmt: skip


@dataclass(frozen=True)
class CvScore:
    """Raw counts for one CV; sums of these give any aggregate."""

    persona: str
    template: str
    fields_right: int
    fields_total: int
    skills: tuple[int, int, int]  # hits, extra, missed
    roles: tuple[int, int, int]
    education: tuple[int, int, int]
    name_ok: int
    name_total: int


def score_profile(record: DocRecord, profile: CandidateProfile) -> CvScore:
    counts = _Counts()
    _score_cv(record.truth, profile, counts)
    truth_name = record.truth.get("identity", {}).get("name")
    return CvScore(
        persona=record.persona,
        template=record.template,
        fields_right=counts.fields_right,
        fields_total=counts.fields_total,
        skills=(counts.lists["skills"][0], counts.lists["skills"][1], counts.lists["skills"][2]),
        roles=(counts.lists["roles"][0], counts.lists["roles"][1], counts.lists["roles"][2]),
        education=(
            counts.lists["education"][0],
            counts.lists["education"][1],
            counts.lists["education"][2],
        ),
        name_ok=int(truth_name is not None and _norm(profile.identity.name) == _norm(truth_name)),
        name_total=int(truth_name is not None),
    )


def _rate(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def aggregate(scores: Sequence[CvScore]) -> dict[str, float]:
    """Micro-averaged metrics over `scores`, defined as in `metrics cv-parse`."""
    lists = {
        kind: [sum(getattr(s, kind)[i] for s in scores) for i in range(3)]
        for kind in ("skills", "roles", "education")
    }
    hits = sum(v[0] for v in lists.values())
    extra = sum(v[1] for v in lists.values())
    missed = sum(v[2] for v in lists.values())
    return {
        "field_accuracy": _rate(
            sum(s.fields_right for s in scores), sum(s.fields_total for s in scores)
        ),
        "skills_f1": prf(*lists["skills"]).f1 or 0.0,
        "roles_f1": prf(*lists["roles"]).f1 or 0.0,
        "education_f1": prf(*lists["education"]).f1 or 0.0,
        "hallucination_rate": _rate(extra, hits + extra),
        "omission_rate": _rate(missed, hits + missed),
        "name_accuracy": _rate(sum(s.name_ok for s in scores), sum(s.name_total for s in scores)),
    }


def metric_ci(scores: Sequence[CvScore], metric: str) -> tuple[float, float]:
    return bootstrap_ci(scores, lambda s: aggregate(s)[metric])


def paired_delta_ci(
    arm: Sequence[CvScore], baseline: Sequence[CvScore], metric: str
) -> tuple[float, float]:
    return paired_bootstrap_ci(arm, baseline, lambda s: aggregate(s)[metric])


@dataclass
class TrainedModels:
    lines: dict[str, LineModel] = field(default_factory=dict)
    tagger: HeaderTagger | None = None
    seconds: float = 0.0
    crf_bytes: int = 0
    crf_examples: int = 0


def train_models(records: Sequence[DocRecord], workdir: Path) -> TrainedModels:
    """Fit both line learners and the CRF on `records` (deterministic)."""
    started = time.perf_counter()
    rows = [row for r in records for row in r.features]
    labels = [label for r in records for label in r.labels]
    models = TrainedModels()
    for kind in ("logreg", "gboost"):
        models.lines[kind] = train_line_model(rows, labels, kind)
    examples = [
        example for r in records for example in header_examples(r.line_texts, r.labels, r.truth)
    ]
    path = workdir / "header.crfsuite"
    train_crf(examples, path)
    models.tagger = HeaderTagger(path)
    models.crf_bytes = path.stat().st_size
    models.crf_examples = len(examples)
    models.seconds = time.perf_counter() - started
    return models


def hooks_for(arm: Arm, record: DocRecord, models: TrainedModels) -> MlHooks | None:
    if arm.lines is None and not arm.crf and arm.ner is None:
        return None
    context = None
    if arm.lines is not None:
        context = context_from_features(
            record.text, record.layout, record.features, models.lines[arm.lines]
        )
    tagger = models.tagger if arm.crf else None
    return MlHooks(context, tagger, arm.ner, heading_mode=arm.heading_mode, veto=arm.veto)


def parse_with(record: DocRecord, hooks: MlHooks | None) -> CandidateProfile:
    with use_hooks(hooks):
        return parse_cv_text(record.text, source_file_hash=record.digest, parse_method="pdfplumber")


@dataclass
class FoldResult:
    name: str
    test_families: list[str]
    train_families: list[str]
    scores: dict[str, list[CvScore]]
    seconds: dict[str, float]
    train_seconds: float
    crf_bytes: int
    crf_examples: int


def run_fold(
    name: str,
    train: Sequence[DocRecord],
    test: Sequence[DocRecord],
    arms: Sequence[Arm] = ARMS,
    progress: Callable[[str], None] | None = None,
) -> FoldResult:
    """Train on `train`, then parse every CV of `test` once per arm."""
    with tempfile.TemporaryDirectory(prefix="odyssean-cvml-") as tmp:
        models = train_models(train, Path(tmp))
        scores: dict[str, list[CvScore]] = {}
        seconds: dict[str, float] = {}
        for arm in arms:
            started = time.perf_counter()
            scores[arm.name] = [
                score_profile(r, parse_with(r, hooks_for(arm, r, models))) for r in test
            ]
            seconds[arm.name] = time.perf_counter() - started
            if progress:
                progress(f"{name}: {arm.name} done")
    return FoldResult(
        name=name,
        test_families=sorted({r.family for r in test}),
        train_families=sorted({r.family for r in train}),
        scores=scores,
        seconds=seconds,
        train_seconds=models.seconds,
        crf_bytes=models.crf_bytes,
        crf_examples=models.crf_examples,
    )


def fold_to_json(fold: FoldResult) -> dict[str, object]:
    return {
        "name": fold.name,
        "train_families": fold.train_families,
        "test_families": fold.test_families,
        "train_seconds": round(fold.train_seconds, 2),
        "crf_bytes": fold.crf_bytes,
        "crf_examples": fold.crf_examples,
        "seconds": {k: round(v, 2) for k, v in fold.seconds.items()},
        "scores": {arm: [asdict(s) for s in rows] for arm, rows in fold.scores.items()},
    }


def macro(by_family: Mapping[str, Sequence[CvScore]], metric: str) -> float:
    """Mean of a metric over families (each family counts once, whatever its size)."""
    values = [aggregate(rows)[metric] for rows in by_family.values() if rows]
    return sum(values) / len(values) if values else 0.0


def _resample(rows: Sequence[CvScore], rng: random.Random) -> list[CvScore]:
    return [rows[rng.randrange(len(rows))] for _ in rows]


def macro_ci(by_family: Mapping[str, Sequence[CvScore]], metric: str) -> tuple[float, float]:
    """95 percent interval of the macro metric, resampling CVs within each family."""
    rng = random.Random(BOOTSTRAP_SEED)  # noqa: S311
    draws = [
        macro({f: _resample(r, rng) for f, r in by_family.items() if r}, metric)
        for _ in range(DEFAULT_RESAMPLES)
    ]
    return (percentile(draws, LOW_Q), percentile(draws, HIGH_Q))


def macro_delta_ci(
    arm: Mapping[str, Sequence[CvScore]], base: Mapping[str, Sequence[CvScore]], metric: str
) -> tuple[float, float]:
    """95 percent interval of macro(arm) - macro(base), CV i resampled together in both."""
    rng = random.Random(BOOTSTRAP_SEED)  # noqa: S311
    draws: list[float] = []
    for _ in range(DEFAULT_RESAMPLES):
        picks = {f: [rng.randrange(len(r)) for _ in r] for f, r in arm.items() if r}
        left = {f: [arm[f][i] for i in p] for f, p in picks.items()}
        right = {f: [base[f][i] for i in p] for f, p in picks.items()}
        draws.append(macro(left, metric) - macro(right, metric))
    return (percentile(draws, LOW_Q), percentile(draws, HIGH_Q))
