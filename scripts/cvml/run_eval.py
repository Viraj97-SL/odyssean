"""Run the EXP-018 evaluation and print the result tables (markdown) plus a JSON summary.

    uv run python -W ignore scripts/cvml/run_eval.py --h4-root ../wt-spec002 --out results.json

Families: the original set, held-out 1 to 3 (this repo) and held-out 4 (read from `--h4-root`,
read-only; skipped when absent). Folds: leave one family out (macro over the families), and the
fixed protocol original + 1 + 2 to 3, to 4, and original + 1 + 2 + 3 to 4. Deterministic.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from odyssean.cv.ml.dataset import (
    PII_DIRS,
    DocRecord,
    family_available,
    load_family,
)
from odyssean.cv.ml.evaluate import (
    ARMS,
    CvScore,
    FoldResult,
    aggregate,
    fold_to_json,
    macro,
    macro_ci,
    macro_delta_ci,
    metric_ci,
    paired_delta_ci,
    run_fold,
)
from odyssean.cv.ml.names_eval import (
    NameTally,
    false_positive_cost,
    load_pii_docs,
    name_finders,
    score_names,
)
from odyssean.metrics.pii_eval import run_pii_eval
from odyssean.privacy.redaction import Redactor

FAMILIES = ("original", "h1", "h2", "h3", "h4")
BASE = "A0 rules"
TABLE_METRICS = ("field_accuracy", "roles_f1", "hallucination_rate", "omission_rate")


def _log(message: str) -> None:
    sys.stderr.write(message + "\n")


def load_all(repo: Path, h4_root: Path | None) -> dict[str, list[DocRecord]]:
    records: dict[str, list[DocRecord]] = {}
    for family in FAMILIES:
        root = h4_root if family == "h4" else repo
        if root is not None and family_available(root, family):
            records[family] = load_family(root, family)
            _log(f"loaded {family}: {len(records[family])} CVs")
    return records


def folds(
    records: dict[str, list[DocRecord]],
) -> list[tuple[str, list[DocRecord], list[DocRecord]]]:
    out: list[tuple[str, list[DocRecord], list[DocRecord]]] = []
    for held in records:
        train = [r for f, rows in records.items() if f != held for r in rows]
        out.append((f"lofo-{held}", train, records[held]))
    early = [r for f in ("original", "h1", "h2") if f in records for r in records[f]]
    for target in ("h3", "h4"):
        if target in records:
            out.append((f"o12-to-{target}", early, records[target]))
    return out


def fmt(value: float) -> str:
    return f"{value:.3f}"


def ci_cell(rows: Sequence[CvScore], metric: str) -> str:
    low, high = metric_ci(rows, metric)
    return f"{fmt(aggregate(rows)[metric])} [{fmt(low)}, {fmt(high)}]"


def fold_table(fold: FoldResult) -> str:
    head = "| Arm | " + " | ".join(TABLE_METRICS) + " | name acc | dField vs A0 (95% CI) |"
    lines = [head, "|---|" + "---|" * (len(TABLE_METRICS) + 2)]
    base = fold.scores[BASE]
    for arm, rows in fold.scores.items():
        cells = [ci_cell(rows, m) for m in TABLE_METRICS]
        low, high = paired_delta_ci(rows, base, "field_accuracy")
        delta = (
            ""
            if arm == BASE
            else f"{fmt(aggregate(rows)['field_accuracy'] - aggregate(base)['field_accuracy'])} [{fmt(low)}, {fmt(high)}]"
        )
        lines.append(
            f"| {arm} | {' | '.join(cells)} | {fmt(aggregate(rows)['name_accuracy'])} | {delta} |"
        )
    return "\n".join(lines)


def lofo_macro_table(results: dict[str, FoldResult], families: Sequence[str]) -> str:
    per_arm = {arm: {f: results[f"lofo-{f}"].scores[arm] for f in families} for arm in ARMS_NAMES}
    head = (
        "| Arm | "
        + " | ".join(f"{f}" for f in families)
        + " | macro field acc [95% CI] | macro roles F1 | macro halluc. | macro omission | macro delta field vs A0 [CI] |"
    )
    lines = [head, "|---|" + "---|" * (len(families) + 5)]
    for arm, by_family in per_arm.items():
        cells = [fmt(aggregate(by_family[f])["field_accuracy"]) for f in families]
        low, high = macro_ci(by_family, "field_accuracy")
        delta = ""
        if arm != BASE:
            d_low, d_high = macro_delta_ci(by_family, per_arm[BASE], "field_accuracy")
            diff = macro(by_family, "field_accuracy") - macro(per_arm[BASE], "field_accuracy")
            delta = f"{diff:+.3f} [{d_low:+.3f}, {d_high:+.3f}]"
        lines.append(
            f"| {arm} | {' | '.join(cells)} | {fmt(macro(by_family, 'field_accuracy'))} [{fmt(low)}, {fmt(high)}] "
            f"| {fmt(macro(by_family, 'roles_f1'))} | {fmt(macro(by_family, 'hallucination_rate'))} "
            f"| {fmt(macro(by_family, 'omission_rate'))} | {delta} |"
        )
    return "\n".join(lines)


ARMS_NAMES = tuple(a.name for a in ARMS)


def names_section(repo: Path, h4_root: Path | None) -> tuple[str, dict[str, Any]]:
    finders = name_finders()
    totals = {k: NameTally() for k in finders}
    lines = [
        "| Family | Arm | names | recall | name precision | lenient precision | name spans | stray spans on traps |",
        "|---|---|---|---|---|---|---|---|",
    ]
    data: dict[str, Any] = {}
    for family, rel in PII_DIRS.items():
        root = h4_root if family == "h4" else repo
        if root is None or not (root / "docs" / "evals" / rel / "pii.jsonl").exists():
            continue
        docs = load_pii_docs(root / "docs" / "evals" / rel)
        for arm, finder in finders.items():
            tally = score_names(docs, finder)
            totals[arm].docs += tally.docs
            for key in ("names", "found", "spans", "span_hits", "lenient_hits", "trap_spans"):
                setattr(totals[arm], key, getattr(totals[arm], key) + getattr(tally, key))
            totals[arm].stray += tally.stray
            lines.append(_name_row(family, arm, tally))
            data[f"{family}/{arm}"] = _name_json(tally)
    for arm, tally in totals.items():
        lines.append(_name_row("all", arm, tally))
        data[f"all/{arm}"] = _name_json(tally)
    return "\n".join(lines), data


def _name_row(family: str, arm: str, t: NameTally) -> str:
    return (
        f"| {family} | {arm} | {t.names} | {fmt(t.recall)} | {fmt(t.precision)} "
        f"| {fmt(t.lenient_precision)} | {t.spans} | {t.trap_spans} |"
    )


def _name_json(t: NameTally) -> dict[str, Any]:
    return {
        "names": t.names, "found": t.found, "spans": t.spans, "span_hits": t.span_hits,
        "lenient_hits": t.lenient_hits, "trap_spans": t.trap_spans,
        "recall": round(t.recall, 4), "precision": round(t.precision, 4),
        "lenient_precision": round(t.lenient_precision, 4), "stray_sample": t.stray[:12],
    }  # fmt: skip


def harness_section(repo: Path, h4_root: Path | None) -> str:
    from odyssean.cv.ml.ner import SpacyPersonDetector

    lines = [
        "| Split | Detector | recall | direct recall | name recall | precision | f2 | trap FP rate |",
        "|---|---|---|---|---|---|---|---|",
    ]
    arms = {"rules": Redactor(), "rules + ner": Redactor(detectors=[SpacyPersonDetector()])}
    for family, rel in PII_DIRS.items():
        root = h4_root if family == "h4" else repo
        if root is None:
            continue
        split_root = root / "docs" / "evals" / rel.removesuffix("pii").rstrip("/")
        if not (root / "docs" / "evals" / rel / "pii.jsonl").exists():
            continue
        for name, redactor in arms.items():
            m = run_pii_eval(
                split_root if rel != "pii" else root / "docs" / "evals", redactor
            ).overall.metrics
            lines.append(
                f"| {family} | {name} | {fmt(m['recall'])} | {fmt(m['direct_recall'])} | {fmt(m['name_recall'])} "
                f"| {fmt(m['precision'])} | {fmt(m['f2'])} | {fmt(m['trap_fp_rate'])} |"
            )
    return "\n".join(lines)


def cost_section(records: dict[str, list[DocRecord]]) -> tuple[str, dict[str, Any]]:
    rows = false_positive_cost([r for rs in records.values() for r in rs])
    lines = ["| Text class | mentions | tagged PERSON | rate | examples |", "|---|---|---|---|---|"]
    data: dict[str, Any] = {}
    for kind, row in rows.items():
        rate = row.tagged / row.mentions if row.mentions else 0.0
        examples = "; ".join(sorted({e.replace(chr(10), " ") for e in row.examples})[:4])
        lines.append(f"| {kind} | {row.mentions} | {row.tagged} | {fmt(rate)} | {examples} |")
        data[kind] = {"mentions": row.mentions, "tagged": row.tagged, "rate": round(rate, 4)}
    return "\n".join(lines), data


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--h4-root", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    started = time.perf_counter()
    records = load_all(args.repo.resolve(), args.h4_root.resolve() if args.h4_root else None)
    results: dict[str, FoldResult] = {}
    for name, train, test in folds(records):
        results[name] = run_fold(name, train, test, progress=_log)
    present = [f for f in FAMILIES if f in records]
    out: list[str] = [
        "## Leave-one-family-out, field accuracy per held-out family",
        lofo_macro_table(results, present),
    ]
    for name, fold in results.items():
        out += [
            "",
            f"## Fold {name} (train {fold.train_families}, test {fold.test_families}, n={len(next(iter(fold.scores.values())))})",
            fold_table(fold),
        ]
    names_md, names_json = names_section(
        args.repo.resolve(), args.h4_root.resolve() if args.h4_root else None
    )
    out += [
        "",
        "## Names on the PII sets",
        names_md,
        "",
        "## Harness metrics (metrics pii)",
        harness_section(args.repo.resolve(), args.h4_root.resolve() if args.h4_root else None),
    ]
    cost_md, cost_json = cost_section(records)
    out += ["", "## False-positive cost of the NER on non-name text", cost_md]
    sys.stdout.write("\n".join(out) + "\n")
    summary = {
        "families": {f: len(r) for f, r in records.items()},
        "folds": {n: fold_to_json(f) for n, f in results.items()},
        "names": names_json,
        "cost": cost_json,
        "wall_seconds": round(time.perf_counter() - started, 1),
    }
    if args.out is not None:
        args.out.write_text(json.dumps(summary, indent=1, sort_keys=True), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
