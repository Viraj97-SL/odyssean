"""Export the labelled lines and role-header token sequences the models train on (EXP-018).

    uv run python scripts/cvml/export_labels.py --out labels.jsonl [--h4-root ../wt-spec002]

One JSON object per line of every CV: family, template, persona, text, class label and the
layout features. Labels come from the generators' truth files (`odyssean.cv.ml.labels`), never
from the rule parser. A second file, `<out>.tokens.jsonl`, holds the token tags of the role
headers that the CRF trains on. The output is synthetic text only (no real person) and is not
committed; it is rebuilt from the committed PDFs in a few seconds.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from odyssean.cv.ml.crf_model import header_examples
from odyssean.cv.ml.dataset import FAMILY_DIRS, DocRecord, family_available, load_family


def load_records(repo: Path, h4_root: Path | None) -> list[DocRecord]:
    records: list[DocRecord] = []
    for family in FAMILY_DIRS:
        root = h4_root if family == "h4" else repo
        if root is not None and family_available(root, family):
            records += load_family(root, family)
    return records


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--h4-root", type=Path, default=None)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    records = load_records(args.repo.resolve(), args.h4_root.resolve() if args.h4_root else None)
    with args.out.open("w", encoding="utf-8") as lines_out:
        for record in records:
            for text, label, feats in zip(
                record.line_texts, record.labels, record.features, strict=True
            ):
                row = {"family": record.family, "template": record.template,
                       "persona": record.persona, "text": text, "label": label,
                       "features": {k: round(v, 4) for k, v in feats.items()}}  # fmt: skip
                lines_out.write(json.dumps(row, sort_keys=True) + "\n")
    tokens_path = args.out.with_suffix(".tokens.jsonl")
    with tokens_path.open("w", encoding="utf-8") as tokens_out:
        for record in records:
            for lines, tags in header_examples(record.line_texts, record.labels, record.truth):
                row = {"family": record.family, "tags": tags, "n_tokens": str(len(lines))}
                tokens_out.write(json.dumps(row, sort_keys=True) + "\n")
    digest = hashlib.sha256(args.out.read_bytes()).hexdigest()
    print(f"{len(records)} CVs, labels sha256 {digest}")  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
