"""FR-19, FR-14, NFR-1: `odyssean eval run EXP-021` builds, refuses without recordings, replays.

Synthetic data under tmp paths only; no LLM is called (the recordings come from a stub).
"""

import subprocess
from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

from label_env import LabelEnv, MakeEnv
from odyssean.cli import app
from odyssean.config.settings import load_settings
from odyssean.evals.experiments.judge_arm import judge_pairs
from odyssean.evals.freeze import freeze
from odyssean.evals.labels import Decision, LabelRecord
from odyssean.evals.pair_set import load_pair_set
from odyssean.evals.records import load_records
from odyssean.evals.sample_file import read_sample
from odyssean.evals.service import LABELS_LOCAL
from odyssean.llm.protocol import LLMResponse
from odyssean.llm.recording import RecordingClient, RecordingStore
from odyssean.storage.eval_store import ensure_eval_store

GRADES: tuple[int, ...] = (0, 1, 2, 3, 3, 0, 2, 1)
EXP = "# EXP-021: Synthetic\n\n## Metrics and decision rule (fixed before running)\nKappa 0.6.\n"


class _Judge:
    name = "stub"
    enabled = True

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        return LLMResponse(text='{"score": 0.9}', cost_usd=0.0)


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
    (env.data_dir / "eval" / env.set_name / LABELS_LOCAL).write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    evals = tmp_path / "docs" / "evals"
    freeze(env.data_dir, env.set_name, evals, today=date(2026, 12, 15))
    return env, evals


def _git(repo: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603 - fixed argv for a throwaway test repo
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],  # noqa: S607
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _invoke(tmp_path: Path, *extra: str) -> tuple[int, str]:
    args = [
        "eval", "run", "EXP-021", "--pairs", str(tmp_path / "pairs.json"),
        "--repo", str(tmp_path / "repo"), "--recordings", str(tmp_path / "rec"),
        "--evals-root", str(tmp_path / "docs" / "evals"), "--resamples", "100", *extra,
    ]  # fmt: skip
    result = CliRunner().invoke(app, args)
    return result.exit_code, result.output


def test_cli_builds_refuses_without_recordings_then_replays(
    make_env: MakeEnv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-19, NFR-1: build-only, a refused run without recordings, then a replayed table."""
    env, _ = _frozen(make_env, tmp_path)
    repo = tmp_path / "repo"
    (repo / "docs" / "experiments").mkdir(parents=True)
    (repo / "docs" / "experiments" / "EXP-021.md").write_text(EXP, encoding="utf-8")
    (repo / "uv.lock").write_text("lock\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", "docs/experiments/EXP-021.md", "uv.lock")
    _git(repo, "commit", "-q", "-m", "init", "--no-gpg-sign")
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(env.data_dir))
    monkeypatch.delenv("ODYSSEAN_DATABASE_URL", raising=False)

    code, out = _invoke(tmp_path, "--from-labels", "relevance", "--build-only")
    assert code == 0, out
    assert "8 graded pairs" in out

    code, out = _invoke(tmp_path)
    assert code == 3
    assert "refused" in out

    settings = load_settings()
    recorder = RecordingClient(
        store=RecordingStore(tmp_path / "rec"),
        provider=settings.llm.provider,
        model=settings.llm.model or "unset",
        mode="record",
        inner=_Judge(),
    )
    pairs, _ = load_pair_set(tmp_path / "pairs.json")
    judge_pairs(pairs, recorder)

    code, out = _invoke(tmp_path)
    assert code == 0, out
    assert "| judge |" in out
    assert "| judge_cross | not run" in out
    assert "human \\ judge" in out
    assert "Intra-rater ceiling" in out
    engine = ensure_eval_store(settings)
    records = load_records(engine, "EXP-021")
    engine.dispose()
    assert [(r.manifest.arm, r.outcome.status) for r in records] == [("judge", "ok")]
    assert records[0].manifest.data_hashes["pairs"]
    run_settings = records[0].manifest.run_settings
    assert set(run_settings) == {"mode", "thinking_level", "thinking_budget", "max_output_tokens"}
    assert (run_settings["mode"], run_settings["max_output_tokens"]) == ("replay", 50)

    code, out = _invoke(tmp_path, "--arm", "nope")
    assert code == 1
    assert "unknown arm" in out
