"""Scoring of the dedup (stage 4) and enrichment (stage 5) rules on labelled items (FR-34).

Both run the production rule code (`exact_merges`, `fuzzy_merges`, `enrich_job`) on the items'
text; nothing here is a re-implementation of a rule. Items are read as GoldenItems whose `input`
is `{title, company, location, description}` (or `{a, b}` of those for dedup pairs).

Skills are scored twice: as extracted, and after the employer's name is removed from the text.
The enrichment stage reads only the title and description (T70), but a posting nearly always
names its employer in the description, and an employer such as "Snowflake" then reads as a skill.
The gap between the two scores is reported (`skills_employer_leak_count`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from odyssean.config.settings import DedupSettings, SalarySettings
from odyssean.dedup.exact import exact_merges
from odyssean.dedup.fuzzy import fuzzy_merges
from odyssean.dedup.models import Candidate, Merge
from odyssean.enrich.job import EnrichContext, EnrichInput, enrich_job
from odyssean.enrich.skills import extract_skills
from odyssean.enrich.sponsorship import SponsorIndex
from odyssean.metrics import functions as fn
from odyssean.metrics.baseline_models import DatasetKind, Detail, MetricResult
from odyssean.metrics.datasets import LoadedSet
from odyssean.normalise.company import normalise_company

SANITY_SOURCE: Final = "sanity"
FIRST_SEEN: Final = datetime(2026, 1, 5, tzinfo=UTC)
CATEGORICAL: Final = ("role_family", "seniority", "work_model", "offers_sponsorship")
SALARY_TOLERANCE_GBP: Final = 0.5


def _fields(raw: Mapping[str, Any]) -> dict[str, str]:
    return {k: str(raw.get(k, "")) for k in ("title", "company", "location", "description")}


def _candidate(job_id: str, raw: Mapping[str, Any], order: int) -> Candidate:
    f = _fields(raw)
    return Candidate(
        job_id=job_id,
        company_norm=normalise_company(f["company"]),
        title=f["title"],
        location_raw=f["location"],
        description_text=f["description"],
        first_seen_at=FIRST_SEEN + timedelta(minutes=order),
    )


def _merges(candidates: Sequence[Candidate], params: DedupSettings) -> list[Merge]:
    """Exact key first, then fuzzy over what is left: the order `run_dedup` uses."""
    exact = exact_merges(candidates)
    away = {m.job_id for m in exact}
    return [*exact, *fuzzy_merges([c for c in candidates if c.job_id not in away], params)]


def _clusters(candidates: Sequence[Candidate], merges: Sequence[Merge]) -> dict[str, str]:
    parent = {m.job_id: m.merged_into for m in merges}
    roots: dict[str, str] = {}
    for cand in candidates:
        root = cand.job_id
        while root in parent:
            root = parent[root]
        roots[cand.job_id] = root
    return roots


def _result(
    metric: tuple[str, int, str, str], data: LoadedSet | None, **kwargs: Any
) -> MetricResult:
    ident, stage, name, unit = metric
    kind: DatasetKind = data.kind if data else "none"
    snapshot = data.info.snapshot_id if data else None
    return MetricResult(
        id=ident,
        stage=stage,
        name=name,
        unit=unit,
        dataset=snapshot,
        dataset_kind=kind,
        **kwargs,
    )


def _pair_items(data: LoadedSet) -> list[tuple[str, Mapping[str, Any], Mapping[str, Any], bool]]:
    return [
        (i.item_id, i.input["a"], i.input["b"], bool(i.labels["is_duplicate"]))
        for i in data.items
        if "a" in i.input and "b" in i.input and "is_duplicate" in i.labels
    ]


def evaluate_dedup(data: LoadedSet, params: DedupSettings, seed: int) -> list[MetricResult]:
    """Pair precision/recall/F1 (each pair alone) and B-cubed F1 (all postings together)."""
    pairs = _pair_items(data)
    if not pairs:
        return []
    predicted: list[bool] = []
    everyone: list[Candidate] = []
    truth: dict[str, str] = {}
    for index, (item_id, a, b, duplicate) in enumerate(pairs):
        left, right = (
            _candidate(f"{item_id}:a", a, 2 * index),
            _candidate(f"{item_id}:b", b, 2 * index + 1),
        )
        predicted.append(bool(_merges([left, right], params)))
        everyone += [left, right]
        truth[left.job_id] = f"{item_id}:a"
        truth[right.job_id] = f"{item_id}:a" if duplicate else f"{item_id}:b"
    actual = [p[3] for p in pairs]

    def f1_of(idx: list[int]) -> float | None:
        tp = sum(predicted[i] and actual[i] for i in idx)
        fp = sum(predicted[i] and not actual[i] for i in idx)
        fn_ = sum(not predicted[i] and actual[i] for i in idx)
        return fn.prf(tp, fp, fn_).f1

    score = f1_of(list(range(len(pairs))))
    prf = fn.prf(
        sum(p and a for p, a in zip(predicted, actual, strict=True)),
        sum(p and not a for p, a in zip(predicted, actual, strict=True)),
        sum(a and not p for p, a in zip(predicted, actual, strict=True)),
    )
    clusters = _clusters(everyone, _merges(everyone, params))
    cubed = fn.bcubed(clusters, truth)
    return [
        _result(
            ("s4.pair_f1", 4, "Dedup pairwise F1", "ratio"),
            data,
            value=fn.rounded(score),
            ci95=_ci(len(pairs), f1_of, seed),
            n=len(pairs),
            detail={"precision": fn.rounded(prf.precision), "recall": fn.rounded(prf.recall)},
        ),
        _result(
            ("s4.bcubed_f1", 4, "Dedup B-cubed F1", "ratio"),
            data,
            value=fn.rounded(cubed.f1),
            n=len(everyone),
            detail={
                "precision": fn.rounded(cubed.precision),
                "recall": fn.rounded(cubed.recall),
                "unique_count_error": fn.rounded(fn.unique_count_error(clusters, truth)),
            },
        ),
    ]


def _ci(size: int, statistic: Any, seed: int) -> tuple[float, float] | None:
    interval = fn.bootstrap_ci(size, statistic, seed)
    return None if interval is None else (round(interval[0], 6), round(interval[1], 6))


def _enrich_context() -> EnrichContext:
    return EnrichContext(
        SalarySettings(), SponsorIndex.from_names([]), uk_sources=frozenset({SANITY_SOURCE})
    )


def _enrich(item_id: str, raw: Mapping[str, Any], ctx: EnrichContext) -> dict[str, Any]:
    f = _fields(raw)
    return enrich_job(
        EnrichInput(
            job_id=item_id,
            source=SANITY_SOURCE,
            title=f["title"],
            company_norm=normalise_company(f["company"]),
            description_text=f["description"],
            location_raw=f["location"],
        ),
        ctx,
    )


def _salary_pair(low: Any, high: Any) -> tuple[float, float] | None:
    return None if low is None or high is None else (float(low), float(high))


def _categorical_scores(
    rows: Sequence[tuple[Mapping[str, Any], dict[str, Any]]], idx: list[int]
) -> dict[str, float]:
    scores: dict[str, float] = {}
    for key in CATEGORICAL:
        chosen = [rows[i] for i in idx if key in rows[i][0]]
        if not chosen:
            continue
        score = fn.macro_f1([str(t[key]) for t, _ in chosen], [str(p[key]) for _, p in chosen])
        scores[key] = score or 0.0
    return scores


def evaluate_attributes(data: LoadedSet, seed: int, skills: LoadedSet | None) -> list[MetricResult]:
    """Macro-F1 of role family, seniority, work model and sponsorship; salary error; skills F1."""
    ctx = _enrich_context()
    rows = [(i.labels, _enrich(i.item_id, i.input, ctx)) for i in data.items]
    everyone = list(range(len(rows)))
    per_field = _categorical_scores(rows, everyone)
    if not per_field:
        return []

    def mean_f1(idx: list[int]) -> float | None:
        scores = _categorical_scores(rows, idx)
        return sum(scores.values()) / len(scores) if scores else None

    detail: Detail = {f"{k}_macro_f1": fn.rounded(v) for k, v in per_field.items()}
    detail.update(_skill_detail(skills))
    mean = sum(per_field.values()) / len(per_field)
    return [
        _result(
            ("s5.field_f1", 5, "Enrichment field macro-F1 (mean)", "ratio"),
            data,
            value=fn.rounded(mean),
            ci95=_ci(len(rows), mean_f1, seed),
            n=len(rows),
            detail=detail,
        ),
        _salary_result(data, rows),
    ]


def _salary_result(
    data: LoadedSet, rows: Sequence[tuple[Mapping[str, Any], dict[str, Any]]]
) -> MetricResult:
    scored = [(t, p) for t, p in rows if "salary_min_gbp_year" in t]
    truth = [_salary_pair(t["salary_min_gbp_year"], t["salary_max_gbp_year"]) for t, _ in scored]
    found = [
        _salary_pair(p["salary_annual_gbp_min"], p["salary_annual_gbp_max"]) for _, p in scored
    ]
    err = fn.salary_midpoint_error(truth, found)
    exact = fn.ratio(sum(_same_salary(t, p) for t, p in zip(truth, found, strict=True)), len(truth))
    return _result(
        ("s5.salary_mae", 5, "Annual salary midpoint MAE", "GBP"),
        data,
        value=fn.rounded(err.mae),
        n=len(truth),
        detail={
            "scored": err.scored,
            "missed": err.missed,
            "spurious": err.spurious,
            "tuple_exact_match": fn.rounded(exact),
        },
        status="measured" if err.mae is not None else "no_data",
        reason=None if err.mae is not None else "no item has both a true and a found salary",
    )


def _same_salary(truth: tuple[float, float] | None, found: tuple[float, float] | None) -> bool:
    if truth is None or found is None:
        return truth is found
    return all(abs(a - b) <= SALARY_TOLERANCE_GBP for a, b in zip(truth, found, strict=True))


def _without_employer(text: str, company: str) -> str:
    """`text` with the employer's name (as written and as normalised) cut out."""
    for name in {company, normalise_company(company)} - {""}:
        text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
    return text


def _skill_detail(data: LoadedSet | None) -> Detail:
    keys: Detail = {
        "skills_dataset": None,
        "skills_micro_f1": None,
        "skills_micro_f1_employer_adjusted": None,
        "skills_employer_leak_count": None,
    }
    if data is None:
        return keys
    truth: list[set[str]] = []
    raw_found: list[set[str]] = []
    adjusted: list[set[str]] = []
    for item in data.items:
        if "skills" not in item.labels:
            continue
        f = _fields(item.input)
        text = f"{f['title']}\n{f['description']}"
        truth.append(set(item.labels["skills"]))
        raw_found.append({s.label for s in extract_skills(text)})
        adjusted.append({s.label for s in extract_skills(_without_employer(text, f["company"]))})
    if not truth:
        return keys
    return {
        "skills_dataset": data.info.snapshot_id,
        "skills_micro_f1": fn.rounded(fn.set_micro_f1(truth, raw_found).f1),
        "skills_micro_f1_employer_adjusted": fn.rounded(fn.set_micro_f1(truth, adjusted).f1),
        "skills_employer_leak_count": sum(
            len(r - a) for r, a in zip(raw_found, adjusted, strict=True)
        ),
    }
