"""Train the shipped line model and write it with a checksum manifest (EXP-018).

    uv run python scripts/cvml/train.py --out src/odyssean/cv/ml/models

Trains the logistic-regression line classifier on every family in this repo (original, held-out
1 to 3) with the fixed seed in `line_model.SEED`, writes `line_logreg.json` (plain JSON, no
pickle) and `manifest.json` with the file's SHA-256, size, seed, versions and training counts.
Run it twice: the checksum must not change on the same platform and library versions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from importlib.metadata import version
from pathlib import Path

from odyssean.cv.ml.dataset import FAMILY_DIRS, family_available, load_family
from odyssean.cv.ml.line_model import SEED, dump_logreg_json, train_line_model

FAMILIES_IN_REPO = tuple(f for f in FAMILY_DIRS if f != "h4")
MODEL_FILE = "line_logreg.json"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    repo = args.repo.resolve()
    records = [
        r for f in FAMILIES_IN_REPO if family_available(repo, f) for r in load_family(repo, f)
    ]
    rows = [row for r in records for row in r.features]
    labels = [label for r in records for label in r.labels]
    model = train_line_model(rows, labels, "logreg")
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / MODEL_FILE
    path.write_text(dump_logreg_json(model), encoding="utf-8")
    manifest = {
        "file": MODEL_FILE,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "bytes": path.stat().st_size,
        "seed": SEED,
        "classes": model.classes,
        "n_cvs": len(records),
        "n_lines": len(labels),
        "trained_on": list(FAMILIES_IN_REPO),
        "python": platform.python_version(),
        "scikit_learn": version("scikit-learn"),
        "numpy": version("numpy"),
    }
    (args.out / "manifest.json").write_text(
        json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
