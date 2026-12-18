"""FR-15, FR-20, NFR-1, NFR-8: the run manifest, the runner's guards and the stored record."""

import subprocess
from pathlib import Path

import pytest

from odyssean.config.settings import LLMSettings, Settings
from odyssean.evals.experiments.run import RunRefusedError, build_llm_client, run_arm
from odyssean.evals.manifest import ManifestError, RunManifest, collect_manifest
from odyssean.evals.prereg import decision_rule_hash
from odyssean.evals.records import ArmOutcome, ArmRecord, MetricValue, load_records, save_record
from odyssean.llm.live_guard import ApprovalTooLowError, LiveNotRequestedError
from odyssean.llm.protocol import LLMResponse
from odyssean.llm.recording import RecordingClient, RecordingStore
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


def _manifest(repo: Path, **overrides: object) -> RunManifest:
    fields: dict[str, object] = {
        "repo_root": repo,
        "exp_doc": repo / "docs" / "experiments" / "EXP-099.md",
        "experiment": "EXP-099",
        "arm": "bm25",
        "seeds": {"bootstrap": 7},
        "data_hashes": {"pairs": "a" * 64},
        "models": {"sbert": "x@rev1"},
        "prompt_hashes": {"judge": "b" * 64},
        "command": "odyssean eval run EXP-099 --arm bm25",
        "hardware_class": "test-hw",
    }
    fields.update(overrides)
    return collect_manifest(**fields)  # type: ignore[arg-type]


def test_manifest_fields_and_rerun_identical(repo: Path) -> None:
    """FR-15: every manifest field is present; a rerun with the same inputs is identical."""
    first = _manifest(repo)
    assert len(first.git_commit) == 40
    assert first.dirty is False
    assert len(first.uv_lock_hash) == 64
    assert first.python.startswith("3.")
    assert first.os
    assert first.hardware_class == "test-hw"
    assert first.seeds == {"bootstrap": 7}
    assert first.data_hashes == {"pairs": "a" * 64}
    assert first.models == {"sbert": "x@rev1"}
    assert first.prompt_hashes == {"judge": "b" * 64}
    assert first.command == "odyssean eval run EXP-099 --arm bm25"
    assert len(first.exp_blob_hash) == 40
    assert first.decision_rule_hash == decision_rule_hash(EXP_TEXT)
    assert _manifest(repo) == first

    def measure() -> ArmOutcome:
        return ArmOutcome(status="ok", metrics=[MetricValue(name="ndcg_at_10", value=0.5, n=3)])

    one = run_arm(first, measure)
    two = run_arm(_manifest(repo), measure)
    assert one == two
    assert one.run_id == two.run_id


def test_dirty_flag_and_uncommitted_exp_refused(repo: Path) -> None:
    """FR-15, FR-20: a modified tree sets the dirty flag; an uncommitted EXP doc is refused."""
    (repo / "scratch.txt").write_text("x", encoding="utf-8")
    assert _manifest(repo).dirty is True
    (repo / "docs" / "experiments" / "EXP-098.md").write_text(EXP_TEXT, encoding="utf-8")
    with pytest.raises(ManifestError, match="not committed"):
        _manifest(repo, exp_doc=repo / "docs" / "experiments" / "EXP-098.md")


def test_record_round_trips_through_the_eval_store(repo: Path, tmp_path: Path) -> None:
    """FR-15: the record, with its manifest and metrics, is stored and read back unchanged."""
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    outcome = ArmOutcome(
        status="ok",
        metrics=[MetricValue(name="ndcg_at_10", value=0.5, ci_low=0.4, ci_high=0.6, n=3)],
    )
    record = run_arm(_manifest(repo), lambda: outcome)
    save_record(engine, record)
    save_record(engine, record)  # idempotent rerun
    assert load_records(engine, "EXP-099") == [record]
    skipped = ArmRecord(
        run_id="EXP-099-sbert-x",
        manifest=_manifest(repo, arm="sbert"),
        outcome=ArmOutcome(status="skipped", reason="model unavailable: sbert", metrics=[]),
    )
    save_record(engine, skipped)
    assert {r.outcome.status for r in load_records(engine, "EXP-099")} == {"ok", "skipped"}
    engine.dispose()


class _Inner:
    name = "stub"
    enabled = True

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        return LLMResponse(text='{"score": 0.5}')


_PRICED = LLMSettings(provider="gemini", model="m", input_usd_per_mtok=1.0, output_usd_per_mtok=2.0)


def test_records_of_one_arm_come_oldest_first_so_the_latest_run_wins(
    repo: Path, tmp_path: Path
) -> None:
    """A rerun of an arm supersedes the old record even when its run id sorts lower.

    Run ids are content hashes, so ordering by id would report an arbitrary run per arm
    (for example a stale "model unavailable" skip after the model was installed).
    """
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    engine = ensure_eval_store(settings)
    migrate_eval_store(engine, settings)
    old = ArmRecord(
        run_id="EXP-099-sbert-ffff",
        manifest=_manifest(repo, arm="sbert"),
        outcome=ArmOutcome(status="skipped", reason="model unavailable: sbert", metrics=[]),
    )
    new = ArmRecord(
        run_id="EXP-099-sbert-0000",
        manifest=_manifest(repo, arm="sbert"),
        outcome=ArmOutcome(
            status="ok",
            metrics=[MetricValue(name="ndcg_at_10", value=0.7, ci_low=0.6, ci_high=0.8, n=3)],
        ),
    )
    save_record(engine, old)
    save_record(engine, new)

    stored = load_records(engine, "EXP-099")

    assert [r.run_id for r in stored] == ["EXP-099-sbert-ffff", "EXP-099-sbert-0000"]
    assert {r.manifest.arm: r for r in stored}["sbert"].outcome.status == "ok"
    engine.dispose()


def _client(tmp_path: Path, **kw: object) -> RecordingClient:
    args: dict[str, object] = {
        "mode": "replay",
        "store": RecordingStore(tmp_path / "rec"),
        "settings": _PRICED,
        "inner_factory": lambda: _Inner(),
        "live": False,
        "approve_usd": None,
        "calls": 10,
        "input_tokens_per_call": 100,
        "output_tokens_per_call": 10,
        "echo": lambda _line: None,
    }
    args.update(kw)
    return build_llm_client(**args)  # type: ignore[arg-type]


def test_replay_is_default_and_never_builds_the_inner_client(tmp_path: Path) -> None:
    """FR-15, NFR-1: replay needs no flag and holds no inner client."""

    def explode() -> _Inner:
        raise AssertionError("inner client must not be built in replay")

    client = _client(tmp_path, inner_factory=explode)
    assert client.mode == "replay"
    assert client.inner is None


def test_record_mode_needs_live_estimate_and_approval(tmp_path: Path) -> None:
    """FR-14, NFR-1: recording (live) without --live or enough approval is refused."""
    with pytest.raises(LiveNotRequestedError):
        _client(tmp_path, mode="record")
    lines: list[str] = []
    with pytest.raises(ApprovalTooLowError):
        _client(tmp_path, mode="record", live=True, approve_usd=0.0, echo=lines.append)
    assert lines
    assert lines[0].startswith("estimate:")
    ok = _client(tmp_path, mode="record", live=True, approve_usd=1.0)
    assert ok.mode == "record"
    assert ok.inner is not None


def test_missing_recording_is_a_refusal_not_a_skip(tmp_path: Path, repo: Path) -> None:
    """FR-13, FR-15: an arm that hits a missing recording aborts the run with a typed refusal."""
    client = _client(tmp_path)

    def measure() -> ArmOutcome:
        import asyncio

        asyncio.run(client.complete("never recorded"))
        return ArmOutcome(status="ok", metrics=[])

    with pytest.raises(RunRefusedError, match="recording"):
        run_arm(_manifest(repo), measure)
