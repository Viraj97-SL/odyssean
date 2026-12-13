"""The line classifier (EXP-018 arm A1): scikit-learn over per-line features.

Two interchangeable learners: multinomial logistic regression (its weights export to plain JSON,
so a trained model can ship without pickle) and histogram gradient boosting (no safe export, so it
is retrained from the committed data by `scripts/cvml/train.py`). Training is deterministic: fixed
seed, no shuffling that depends on the platform.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

SEED: Final = 20260713
LearnerKind = Literal["logreg", "gboost"]


@dataclass
class LineModel:
    """A fitted learner with the feature order and class list it was trained on."""

    kind: LearnerKind
    names: list[str]
    classes: list[str]
    estimator: Any  # an sklearn Pipeline or HistGradientBoostingClassifier

    def predict_proba(self, rows: Sequence[dict[str, float]]) -> list[dict[str, float]]:
        """Class probabilities per row (rows missing a feature read it as 0.0)."""
        if not rows:
            return []
        matrix = [[row.get(name, 0.0) for name in self.names] for row in rows]
        probs = self.estimator.predict_proba(matrix)
        order = list(self.estimator.classes_)
        return [{str(order[i]): float(p) for i, p in enumerate(vector)} for vector in probs]

    def predict(self, rows: Sequence[dict[str, float]]) -> list[tuple[str, float]]:
        """The most probable class and its probability, per row."""
        return [max(p.items(), key=lambda item: item[1]) for p in self.predict_proba(rows)]


def _new_estimator(kind: LearnerKind) -> Any:
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if kind == "logreg":
        return make_pipeline(
            StandardScaler(),
            LogisticRegression(C=1.0, max_iter=3000, class_weight="balanced", random_state=SEED),
        )
    return HistGradientBoostingClassifier(
        max_iter=120,
        max_depth=4,
        learning_rate=0.1,
        class_weight="balanced",
        early_stopping=False,
        random_state=SEED,
    )


def train_line_model(
    rows: Sequence[dict[str, float]], labels: Sequence[str], kind: LearnerKind = "logreg"
) -> LineModel:
    """Fit a learner on feature rows and their labels."""
    names = sorted({key for row in rows for key in row})
    matrix = [[row.get(name, 0.0) for name in names] for row in rows]
    estimator = _new_estimator(kind)
    estimator.fit(matrix, list(labels))
    return LineModel(kind, names, [str(c) for c in estimator.classes_], estimator)


def dump_logreg_json(model: LineModel) -> str:
    """Serialise a logistic-regression model as JSON (no pickle): scaler, weights, class list.

    Returns text; the caller (scripts/cvml/train.py) writes it, so this package never writes files.
    """
    if model.kind != "logreg":
        raise ValueError("only the logistic-regression learner has a JSON form")
    scaler, clf = model.estimator.steps[0][1], model.estimator.steps[1][1]
    payload = {
        "kind": "logreg",
        "names": model.names,
        "classes": model.classes,
        "mean": [round(float(x), 9) for x in scaler.mean_],
        "scale": [round(float(x), 9) for x in scaler.scale_],
        "coef": [[round(float(x), 9) for x in row] for row in clf.coef_],
        "intercept": [round(float(x), 9) for x in clf.intercept_],
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class JsonLogReg:
    """Scores rows from the JSON form with plain Python, so inference needs no scikit-learn."""

    names: list[str]
    classes: list[str]
    mean: list[float]
    scale: list[float]
    coef: list[list[float]]
    intercept: list[float]

    def predict_proba(self, rows: Sequence[dict[str, float]]) -> list[dict[str, float]]:
        import math

        out: list[dict[str, float]] = []
        for row in rows:
            z = [
                (row.get(n, 0.0) - m) / (s or 1.0)
                for n, m, s in zip(self.names, self.mean, self.scale, strict=True)
            ]
            logits = [
                b + sum(w * x for w, x in zip(weights, z, strict=True))
                for weights, b in zip(self.coef, self.intercept, strict=True)
            ]
            if len(logits) == 1:  # a two-class model keeps one row: class 0 is the zero logit
                logits = [0.0, logits[0]]
            top = max(logits)
            exps = [math.exp(v - top) for v in logits]
            total = sum(exps)
            out.append({c: e / total for c, e in zip(self.classes, exps, strict=True)})
        return out

    def predict(self, rows: Sequence[dict[str, float]]) -> list[tuple[str, float]]:
        return [max(p.items(), key=lambda item: item[1]) for p in self.predict_proba(rows)]


def load_logreg_json(path: Path) -> JsonLogReg:
    data = json.loads(path.read_text(encoding="utf-8"))
    return JsonLogReg(
        names=data["names"],
        classes=data["classes"],
        mean=data["mean"],
        scale=data["scale"],
        coef=data["coef"],
        intercept=data["intercept"],
    )
