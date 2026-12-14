"""SPEC-005 FR-16 / EXP-019: the pair set is built from frozen human relevance labels plus the
local text cache. Everything here is synthetic and lives under tmp paths only."""

from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

from label_env import LabelEnv, MakeEnv
from odyssean.cli import app
from odyssean.evals.freeze import freeze
from odyssean.evals.labels import Decision, LabelRecord
from odyssean.evals.pair_set import PairSetError, load_pair_set
from odyssean.evals.pair_set_build import build_pair_set, write_pair_set
from odyssean.evals.sample_file import read_sample
from odyssean.evals.service import LABELS_LOCAL

GRADES: tuple[int | str, ...] = (0, 1, 2, 3, "unsure", 3)


def _frozen(make_env: MakeEnv, tmp_path: Path) -> tuple[LabelEnv, Path]:
    env = make_env(set_name="relevance", count=len(GRADES))
    sample = read_sample(env.data_dir, env.set_name)
    lines = [
        LabelRecord(
            item_id=item.item_id,
            set_name="relevance",
            job_ids=item.job_ids,
            description_hashes=item.description_hashes,
            persona_id=item.persona_id,
            rubric_version="rubric-test",
            decision=Decision.LABELLED,
            labels={"grade": grade},
        ).model_dump_json()
        for item, grade in zip(sample.items, GRADES, strict=True)
    ]
    path = env.data_dir / "eval" / env.set_name / LABELS_LOCAL
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    evals = tmp_path / "docs" / "evals"
    freeze(env.data_dir, env.set_name, evals, today=date(2026, 12, 14))
    return env, evals


def test_builds_graded_candidates_from_frozen_labels(make_env: MakeEnv, tmp_path: Path) -> None:
    """One query per persona; grades come from the frozen labels, text from the local cache."""
    env, evals = _frozen(make_env, tmp_path)
    built = build_pair_set(env.data_dir, evals, env.set_name)
    assert [q.query_id for q in built.pair_set.queries] == ["persona-ml-junior"]
    query = built.pair_set.queries[0]
    grades = {c.job_id: c.grade for c in query.candidates}
    assert sorted(grades.values()) == [0, 1, 2, 3, 3]
    assert built.unsure_skipped == 1
    assert all(c.text.startswith("Synthetic posting number") for c in query.candidates)
    assert query.cv_text.strip()


def test_refuses_when_cached_text_is_unavailable(make_env: MakeEnv, tmp_path: Path) -> None:
    """A purged text cache refuses the build; no grade is paired with missing text."""
    env, evals = _frozen(make_env, tmp_path)
    (env.data_dir / "eval" / env.set_name / "postings.jsonl").unlink()
    with pytest.raises(PairSetError, match="unavailable"):
        build_pair_set(env.data_dir, evals, env.set_name)


def test_refuses_an_unfrozen_set(make_env: MakeEnv, tmp_path: Path) -> None:
    env = make_env(set_name="relevance", count=2)
    with pytest.raises(PairSetError, match="frozen"):
        build_pair_set(env.data_dir, tmp_path / "docs" / "evals", env.set_name)


def test_refuses_to_write_under_the_human_label_folder(make_env: MakeEnv, tmp_path: Path) -> None:
    env, evals = _frozen(make_env, tmp_path)
    built = build_pair_set(env.data_dir, evals, env.set_name)
    with pytest.raises(PairSetError, match="human"):
        write_pair_set(built.pair_set, evals / "human" / "relevance" / "pairs.json")
    target = tmp_path / "out" / "pairs.json"
    write_pair_set(built.pair_set, target)
    loaded, _ = load_pair_set(target)
    assert loaded == built.pair_set


def test_cli_builds_the_pair_file(
    make_env: MakeEnv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`eval run --from-labels relevance` writes the pair file and stops before running arms."""
    env, evals = _frozen(make_env, tmp_path)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(env.data_dir))
    out = tmp_path / "out" / "pairs.json"
    result = CliRunner().invoke(
        app,
        ["eval", "run", "EXP-098", "--from-labels", "relevance", "--pairs", str(out),
         "--evals-root", str(evals), "--build-only"],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert out.is_file()
    assert "1 unsure" in result.output
