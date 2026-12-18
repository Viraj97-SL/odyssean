"""`eval freeze-results`: the latest stored record per arm becomes a committed results file."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.config.settings import Settings
from odyssean.evals.freeze_results import (
    FreezeResultsError,
    freeze_results,
    results_area,
)
from odyssean.evals.manifest import RunManifest, collect_manifest
from odyssean.evals.prereg import check_results_file
from odyssean.evals.records import ArmOutcome, ArmRecord, MetricValue, save_record
from odyssean.storage.eval_store import ensure_eval_store, migrate_eval_store

EXP_TEXT = (
    "# EXP-099: Synthetic\n\n## Hypothesis\nSynthetic.\n\n"
    "## Metrics and decision rule (fixed before running)\nBeat BM25.\n\n## Results\nnone\n"
)


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed argv for a throwaway test repo
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "docs" / "experiments").mkdir(parents=True)
    (root / "docs" / "experiments" / "EXP-099.md").write_text(EXP_TEXT, encoding="utf-8")
    (root / "uv.lock").write_text("lock-v1\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "docs/experiments/EXP-099.md", "uv.lock")
    _git(root, "commit", "-q", "-m", "init", "--no-gpg-sign")
    return root


def _manifest(repo: Path, arm: str) -> RunManifest:
    return collect_manifest(
        repo_root=repo,
        exp_doc=repo / "docs" / "experiments" / "EXP-099.md",
        experiment="EXP-099",
        arm=arm,
        seeds={"bootstrap": 7},
        data_hashes={"pairs": "a" * 64},
        models={},
        prompt_hashes={},
        command=f"odyssean eval run EXP-099 --arm {arm}",
        hardware_class="test-hw",
    )


def _ok(value: float) -> ArmOutcome:
    return ArmOutcome(
        status="ok",
        metrics=[
            MetricValue(
                name="ndcg_at_10", value=value, ci_low=value - 0.1, ci_high=value + 0.1, n=3
            )
        ],
        per_query={"q1": value},
    )


def _store(tmp_path: Path, records: list[ArmRecord]) -> Settings:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    for record in records:
        save_record(engine, record)
    engine.dispose()
    return settings


def test_writes_the_latest_record_per_arm_with_values_and_intervals(
    repo: Path, tmp_path: Path
) -> None:
    stale = ArmRecord(
        run_id="EXP-099-sbert-ffff",
        manifest=_manifest(repo, "sbert"),
        outcome=ArmOutcome(status="skipped", reason="model unavailable: sbert", metrics=[]),
    )
    latest = ArmRecord(
        run_id="EXP-099-sbert-0000", manifest=_manifest(repo, "sbert"), outcome=_ok(0.7)
    )
    bm25 = ArmRecord(run_id="EXP-099-bm25-1111", manifest=_manifest(repo, "bm25"), outcome=_ok(0.8))
    settings = _store(tmp_path, [stale, latest, bm25])
    out = repo / "docs" / "evals" / "human" / "relevance" / "results"

    path = freeze_results(settings, "EXP-099", out)

    assert path == out / "EXP-099.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert [r["arm"] for r in data["records"]] == ["bm25", "sbert"]
    assert data["metrics"] == {"bm25.ndcg_at_10": 0.8, "sbert.ndcg_at_10": 0.7}
    sbert = data["records"][1]
    assert (sbert["run_id"], sbert["status"]) == ("EXP-099-sbert-0000", "ok")
    assert sbert["intervals"]["ndcg_at_10"] == {
        "low": pytest.approx(0.6),
        "high": pytest.approx(0.8),
        "n": 3,
    }
    assert sbert["per_query"] == {"q1": 0.7}
    assert b"\r\n" not in path.read_bytes()
    check_results_file(path, repo / "docs" / "experiments" / "EXP-099.md")


def test_a_skipped_arm_is_frozen_with_its_reason(repo: Path, tmp_path: Path) -> None:
    skipped = ArmRecord(
        run_id="EXP-099-rerank-2222",
        manifest=_manifest(repo, "rerank"),
        outcome=ArmOutcome(status="skipped", reason="model unavailable: reranker", metrics=[]),
    )
    settings = _store(tmp_path, [skipped])

    path = freeze_results(settings, "EXP-099", tmp_path / "results")

    (record,) = json.loads(path.read_text(encoding="utf-8"))["records"]
    assert (record["status"], record["reason"], record["metrics"]) == (
        "skipped", "model unavailable: reranker", {},
    )  # fmt: skip


def test_no_records_is_refused(tmp_path: Path) -> None:
    settings = _store(tmp_path, [])
    with pytest.raises(FreezeResultsError, match="no stored runs"):
        freeze_results(settings, "EXP-099", tmp_path / "results")


def test_results_area_per_experiment() -> None:
    assert results_area("EXP-019") == "human/relevance"
    assert results_area("EXP-021") == "human/relevance"
    assert results_area("EXP-020") == "human/postings"
    with pytest.raises(FreezeResultsError, match="EXP-022"):
        results_area("EXP-022")


def test_cli_refuses_an_experiment_it_does_not_freeze(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app, ["eval", "freeze-results", "EXP-022", "--evals-root", str(tmp_path)]
    )
    assert result.exit_code == 2
    assert "EXP-022 freezes itself" in result.output


def test_cli_writes_results_under_the_area(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _store(
        tmp_path,
        [
            ArmRecord(
                run_id="EXP-019-bm25-1",
                manifest=_manifest(repo, "bm25").model_copy(update={"experiment": "EXP-019"}),
                outcome=_ok(0.8),
            )
        ],
    )
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(settings.data_dir))

    result = CliRunner().invoke(
        app, ["eval", "freeze-results", "EXP-019", "--evals-root", str(tmp_path / "evals")]
    )

    assert result.exit_code == 0, result.output
    assert (tmp_path / "evals" / "human" / "relevance" / "results" / "EXP-019.json").is_file()
