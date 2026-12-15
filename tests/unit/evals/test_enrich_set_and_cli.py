"""FR-17, FR-18, NFR-1: the posting set from frozen labels, and `eval run EXP-020` end to end.

Everything is synthetic and lives under tmp paths; no LLM is called.
"""

import subprocess
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from label_env import LabelEnv, MakeEnv
from odyssean.cli import app
from odyssean.config.settings import Settings
from odyssean.evals.enrich_set import (
    EnrichSetError,
    build_enrich_set,
    load_enrich_set,
    write_enrich_set,
)
from odyssean.evals.freeze import freeze
from odyssean.evals.labels import Decision, LabelRecord
from odyssean.evals.records import load_records
from odyssean.evals.sample_file import read_sample
from odyssean.evals.service import LABELS_LOCAL
from odyssean.storage.eval_store import ensure_eval_store

SALARY = {"stated": True, "min": 60000, "max": 70000, "currency": "GBP", "period": "year"}
LABELS: tuple[dict[str, Any], ...] = (
    {"role_family": "ml_engineer", "seniority": "senior", "salary": SALARY},
    {"role_family": "other", "seniority": "unsure"},
    {"role_family": "unsure", "seniority": "junior", "salary": {"stated": False}},
    {"role_family": "analyst", "seniority": "mid"},
)
EXP = "# EXP-020: Synthetic\n\n## Metrics and decision rule (fixed before running)\nBeat rules.\n"


def _frozen(make_env: MakeEnv, tmp_path: Path) -> tuple[LabelEnv, Path]:
    env = make_env(set_name="postings", count=len(LABELS))
    sample = read_sample(env.data_dir, env.set_name)
    lines = [
        LabelRecord(
            item_id=item.item_id,
            set_name="postings",
            job_ids=item.job_ids,
            description_hashes=item.description_hashes,
            rubric_version="rubric-test",
            decision=Decision.LABELLED,
            labels=labels,
        ).model_dump_json()
        for item, labels in zip(sample.items, LABELS, strict=True)
    ]
    path = env.data_dir / "eval" / env.set_name / LABELS_LOCAL
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    evals = tmp_path / "docs" / "evals"
    freeze(env.data_dir, env.set_name, evals, today=date(2026, 12, 15))
    return env, evals


def test_builds_posting_set_from_frozen_labels(make_env: MakeEnv, tmp_path: Path) -> None:
    """FR-17: labels join the cached text; unsure fields and a missing salary label drop out."""
    env, evals = _frozen(make_env, tmp_path)
    built = build_enrich_set(env.data_dir, evals, env.set_name)
    items = {i.item_id: i for i in built.enrich_set.items}
    assert len(items) == 4
    assert built.unsure_fields == 2
    first, second, third, fourth = (items[i] for i in env.item_ids)
    assert (first.role_family, first.seniority) == ("ml_engineer", "senior")
    assert first.salary is not None
    assert first.salary.max == 70000
    assert second.seniority is None
    assert second.salary is None
    assert third.role_family is None
    assert third.salary is not None
    assert not third.salary.stated
    assert fourth.text.startswith("Synthetic posting number")
    target = tmp_path / "out" / "postings.json"
    write_enrich_set(built.enrich_set, target)
    loaded, digest = load_enrich_set(target)
    assert loaded == built.enrich_set
    assert len(digest) == 64
    with pytest.raises(EnrichSetError):
        write_enrich_set(built.enrich_set, evals / "human" / "postings" / "x.json")
    with pytest.raises(EnrichSetError):
        load_enrich_set(tmp_path / "missing.json")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed argv for a throwaway test repo
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _invoke(tmp_path: Path, *extra: str) -> tuple[int, str]:
    args = [
        "eval", "run", "EXP-020", "--pairs", str(tmp_path / "postings.json"),
        "--repo", str(tmp_path / "repo"), "--recordings", str(tmp_path / "rec"),
        "--evals-root", str(tmp_path / "docs" / "evals"), "--resamples", "100", *extra,
    ]  # fmt: skip
    result = CliRunner().invoke(app, args)
    return result.exit_code, result.output


def test_cli_builds_runs_rules_and_refuses_unrecorded_llm(
    make_env: MakeEnv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-17, NFR-1: build-only, the rules arm stored and tabled, an unrecorded LLM arm refused."""
    env, _ = _frozen(make_env, tmp_path)
    repo = tmp_path / "repo"
    (repo / "docs" / "experiments").mkdir(parents=True)
    (repo / "docs" / "experiments" / "EXP-020.md").write_text(EXP, encoding="utf-8")
    (repo / "uv.lock").write_text("lock\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", "docs/experiments/EXP-020.md", "uv.lock")
    _git(repo, "commit", "-q", "-m", "init", "--no-gpg-sign")
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(env.data_dir))
    monkeypatch.delenv("ODYSSEAN_DATABASE_URL", raising=False)

    code, out = _invoke(tmp_path, "--from-labels", "postings", "--build-only")
    assert code == 0, out
    assert "4 postings" in out
    assert "2 unsure" in out

    code, out = _invoke(tmp_path, "--arm", "rules")
    assert code == 0, out
    assert "| rules |" in out
    assert "| llm | not run" in out
    assert "rules stay the default" in out
    engine = ensure_eval_store(Settings(_env_file=None, data_dir=env.data_dir))
    records = load_records(engine, "EXP-020")
    engine.dispose()
    assert [(r.manifest.arm, r.outcome.status) for r in records] == [("rules", "ok")]
    assert records[0].manifest.data_hashes["postings"]

    code, out = _invoke(tmp_path, "--arm", "llm")
    assert code == 3
    assert "refused" in out
    code, out = _invoke(tmp_path, "--arm", "nope")
    assert code == 1
    assert "unknown arm" in out
