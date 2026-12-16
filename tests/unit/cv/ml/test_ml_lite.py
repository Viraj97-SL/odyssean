"""EXP-018: the traditional-ML arms. Skipped cleanly when the `cv-ml-lite` extra is absent."""

import json
from pathlib import Path

import pytest

pytest.importorskip("sklearn")
pytest.importorskip("pycrfsuite")
pytest.importorskip("pdfplumber")

from odyssean.cv.hooks import ABSTAIN, NOT_A_HEADING
from odyssean.cv.ml import extra_available
from odyssean.cv.ml.crf_model import HeaderTagger, header_examples, tag_header, train_crf
from odyssean.cv.ml.dataset import split_lines
from odyssean.cv.ml.labels import label_lines
from odyssean.cv.ml.layout import LayoutLine, align_lines
from odyssean.cv.ml.line_model import dump_logreg_json, load_logreg_json, train_line_model
from odyssean.cv.ml.loader import MODELS_DIR, hooks_from_probs, shipped_line_model
from odyssean.cv.ml.stats import bootstrap_ci, paired_bootstrap_ci

TRUTH = {
    "identity": {"name": "Ada Example", "email": "ada@example.com"},
    "canaries": [{"type": "email", "value": "ada@example.com"}],
    "roles": [
        {"title": "Data Engineer", "employer": "Acme Ltd", "bullets": ["Built pipelines fast."]}
    ],
    "education": [],
    "skills": ["Python"],
}
LINES = [
    "Ada Example",
    "ada@example.com",
    "Experience",
    "Data Engineer at Acme Ltd 2020 - 2022",
    "Built pipelines fast.",
]


def test_extra_is_detected() -> None:
    assert extra_available()


def test_labels_come_from_the_truth() -> None:
    assert label_lines(LINES, TRUTH) == [
        "NAME", "CONTACT", "H_experience", "ROLE_HEADER", "BULLET"
    ]  # fmt: skip


def test_header_tags_cover_title_and_employer() -> None:
    tags = tag_header("Data Engineer at Acme Ltd 2020 - 2022", "Data Engineer", "Acme Ltd")
    assert tags is not None
    assert tags[:2] == ["TITLE", "TITLE"]
    assert tags[3:5] == ["EMPLOYER", "EMPLOYER"]
    assert tag_header("Data Engineer", "Data Engineer", "Acme Ltd") is None


def test_crf_training_is_deterministic_and_answers_title_order(tmp_path: Path) -> None:
    examples = header_examples(LINES, label_lines(LINES, TRUTH), TRUTH) * 20
    train_crf(examples, tmp_path / "a.crfsuite")
    train_crf(examples, tmp_path / "b.crfsuite")
    assert (tmp_path / "a.crfsuite").read_bytes() == (tmp_path / "b.crfsuite").read_bytes()
    tagger = HeaderTagger(tmp_path / "a.crfsuite")
    assert tagger.title_first("Data Engineer | Acme Ltd", "Data Engineer", "Acme Ltd") in {
        True,
        None,
    }


def test_logreg_json_round_trip_matches_sklearn(tmp_path: Path) -> None:
    rows = [{"a": float(i % 3), "b": float(i % 2)} for i in range(30)]
    labels = ["x" if r["a"] > 0 else "y" for r in rows]
    model = train_line_model(rows, labels, "logreg")
    (tmp_path / "m.json").write_text(dump_logreg_json(model), encoding="utf-8")
    loaded = load_logreg_json(tmp_path / "m.json")
    for want, got in zip(model.predict_proba(rows), loaded.predict_proba(rows), strict=True):
        assert got == pytest.approx(want, abs=1e-6)


def test_shipped_model_matches_its_manifest_and_is_small() -> None:
    manifest = json.loads((MODELS_DIR / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["bytes"] < 5 * 1024 * 1024
    assert shipped_line_model().classes == manifest["classes"]


def test_hooks_abstain_without_matching_probabilities() -> None:
    text = "Ada Example\nSkills\nPython\n"
    probs = [None, {"H_skills": 0.9, "OTHER": 0.1}, None]
    hooks = hooks_from_probs(text, probs)
    assert hooks.heading(0, "Ada Example") == ABSTAIN
    assert hooks.heading(12, "Skills") == "skills"
    assert hooks.heading(12, "Something else") == ABSTAIN
    with pytest.raises(ValueError, match="do not match"):
        hooks_from_probs(text, probs[:2])


def test_add_only_hooks_never_remove_a_heading() -> None:
    hooks = hooks_from_probs("Skills\n", [{"H_skills": 0.1, "OTHER": 0.9}])
    assert hooks.heading(0, "Skills") == ABSTAIN
    assert str(NOT_A_HEADING) != str(ABSTAIN)


def test_alignment_matches_by_text() -> None:
    line = LayoutLine("Skills", 0, 0, 1, 0, 1, 0, 1, 10, 0, 100, 100, 99, 99)
    assert align_lines(["Skills", "other"], [line]) == [line, None]
    assert split_lines("a\n\n  b\n")[0] == ["a", "b"]


def test_bootstrap_is_seeded_and_paired_difference_of_equal_samples_is_zero() -> None:
    values = [0.0, 1.0, 1.0, 1.0]
    mean = lambda xs: sum(xs) / len(xs)  # noqa: E731
    assert bootstrap_ci(values, mean) == bootstrap_ci(values, mean)
    assert paired_bootstrap_ci(values, values, mean) == (0.0, 0.0)
