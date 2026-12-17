"""FR-15, FR-14, NFR-1: `odyssean eval run` stores records, skips unpinned models, guards live."""

import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.config.settings import Settings
from odyssean.evals.experiments.retrieval_arms import ARM_NAMES
from odyssean.evals.pair_set import PairCandidate, PairQuery, PairSet
from odyssean.evals.records import load_records
from odyssean.storage.eval_store import ensure_eval_store

EXP = "# EXP-098: Synthetic\n\n## Metrics and decision rule (fixed before running)\nBeat BM25.\n"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed argv for a throwaway test repo
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "repo"
    (repo / "docs" / "experiments").mkdir(parents=True)
    (repo / "docs" / "experiments" / "EXP-098.md").write_text(EXP, encoding="utf-8")
    (repo / "uv.lock").write_text("lock\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", "docs/experiments/EXP-098.md", "uv.lock")
    _git(repo, "commit", "-q", "-m", "init", "--no-gpg-sign")
    queries = [
        PairQuery(
            query_id=f"q{i}",
            cv_text="python pytorch nlp",
            candidates=[
                PairCandidate(job_id=f"q{i}a", title="NLP engineer", text="nlp pytorch", grade=3),
                PairCandidate(job_id=f"q{i}b", title="Chef", text="kitchen knives", grade=0),
            ],
        )
        for i in range(4)
    ]
    (tmp_path / "pairs.json").write_text(PairSet(queries=queries).model_dump_json(), "utf-8")
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("ODYSSEAN_DATABASE_URL", raising=False)
    return tmp_path


def _invoke(workspace: Path, *extra: str) -> tuple[int, str]:
    args = [
        "eval", "run", "EXP-098", "--pairs", str(workspace / "pairs.json"),
        "--repo", str(workspace / "repo"), "--recordings", str(workspace / "rec"),
        "--resamples", "100", *extra,
    ]  # fmt: skip
    result = CliRunner().invoke(app, args)
    return result.exit_code, result.output


def test_all_arms_run_skip_and_persist(workspace: Path) -> None:
    """FR-15, FR-16: BM25 runs; the model arms are stored as skipped; the table lists all six."""
    pytest.importorskip("bm25s", reason="the BM25 arm needs the ml extra")
    code, out = _invoke(workspace)
    assert code == 0, out
    for arm in ARM_NAMES:
        assert f"| {arm} |" in out
    assert "model unavailable" in out
    assert "default unchanged" in out.lower()
    settings = Settings(_env_file=None, data_dir=workspace / "data")
    engine = ensure_eval_store(settings)
    records = load_records(engine, "EXP-098")
    engine.dispose()
    assert {r.manifest.arm: r.outcome.status for r in records}["bm25"] == "ok"
    assert len(records) == 6
    bm25 = next(r for r in records if r.manifest.arm == "bm25")
    assert bm25.manifest.command.startswith("odyssean eval run EXP-098")
    assert "--arm all" in bm25.manifest.command


def test_live_without_price_is_refused_before_any_call(workspace: Path) -> None:
    """FR-14, NFR-1: --live with no configured price refuses with exit code 3."""
    code, out = _invoke(workspace, "--arm", "hybrid_rerank_judge", "--live", "--approve-usd", "5")
    assert code == 3
    assert "refused" in out


def test_unknown_arm_and_missing_exp_doc_fail_cleanly(workspace: Path) -> None:
    """FR-15: a bad arm name or an uncommitted EXP doc is an error, not a traceback."""
    code, out = _invoke(workspace, "--arm", "nope")
    assert code == 1
    assert "unknown arm" in out
    (workspace / "repo" / "docs" / "experiments" / "EXP-098.md").rename(
        workspace / "repo" / "docs" / "experiments" / "EXP-097.md"
    )
    code, out = _invoke(workspace, "--arm", "bm25")
    assert code == 1
