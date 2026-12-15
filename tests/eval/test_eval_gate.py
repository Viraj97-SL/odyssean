"""FR-54, AC-54, NFR-9, T-66: `odyssean eval gate` replays frozen metrics offline (L87)."""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest
from typer.testing import CliRunner

from odyssean.cli import app
from odyssean.evals.experiments import gate
from odyssean.evals.experiments.gate import ReplayResult
from odyssean.evals.gate_lock import gates_hash
from odyssean.llm.recording import RecordingMissError

PROMPTS = {"judge": "a" * 64}
MODELS = {"judge": "model-1"}
GATES = "version = 1\n[tolerance]\nkappa = 0.02\nnumeric_faithfulness = 0.0\n"


def _baselines(tmp_path: Path, *, kappa: float = 0.61, faith: float = 1.0) -> Path:
    path = tmp_path / "baselines.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "entries": [
                    {
                        "runner": "fake",
                        "prompt_hashes": PROMPTS,
                        "models": MODELS,
                        "metrics": {
                            "kappa": {"kind": "kappa", "baseline": kappa},
                            "faith": {"kind": "numeric_faithfulness", "baseline": faith},
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def _gates(tmp_path: Path) -> Path:
    path = tmp_path / "gates.toml"
    path.write_text(GATES, encoding="utf-8")
    return path


def _runner(
    kappa: float = 0.61,
    faith: float = 1.0,
    prompts: dict[str, str] | None = None,
    models: dict[str, str] | None = None,
) -> gate.ReplayRunner:
    def run() -> ReplayResult:
        return ReplayResult(
            values={"kappa": kappa, "faith": faith},
            prompt_hashes=prompts or PROMPTS,
            models=models or MODELS,
        )

    return run


def _run(tmp_path: Path, runner: gate.ReplayRunner) -> gate.GateReport:
    return gate.run_gate(_baselines(tmp_path), _gates(tmp_path), {"fake": runner})


def test_metric_prompt_and_model_changes_fail(tmp_path: Path) -> None:
    """AC-54: below tolerance, changed prompt hash and changed model each fail; unchanged passes."""
    assert _run(tmp_path, _runner()).ok
    within = _run(tmp_path, _runner(kappa=0.60))  # 0.01 below, inside 0.02
    assert within.ok
    below = _run(tmp_path, _runner(kappa=0.58))
    assert [f.kind for f in below.findings] == ["metric"]
    zero_tol = _run(tmp_path, _runner(faith=0.999))
    assert [f.kind for f in zero_tol.findings] == ["metric"]
    prompt = _run(tmp_path, _runner(prompts={"judge": "b" * 64}))
    assert [f.kind for f in prompt.findings] == ["prompt"]
    model = _run(tmp_path, _runner(models={"judge": "model-2"}))
    assert [f.kind for f in model.findings] == ["model"]


def test_missing_recording_is_a_failure_not_a_skip(tmp_path: Path) -> None:
    """T-66: a replay miss (stale recordings) fails the gate."""

    def stale() -> ReplayResult:
        raise RecordingMissError("no recording for key")

    report = _run(tmp_path, stale)
    assert [f.kind for f in report.findings] == ["recording"]


def test_unknown_runner_and_unknown_metric_kind_fail(tmp_path: Path) -> None:
    """NFR-4: nothing is skipped silently; an unregistered runner or kind is a finding."""
    report = gate.run_gate(_baselines(tmp_path), _gates(tmp_path), {})
    assert [f.kind for f in report.findings] == ["runner"]
    gates = tmp_path / "gates.toml"
    gates.write_text("version = 1\n[tolerance]\nkappa = 0.02\n", encoding="utf-8")
    report = gate.run_gate(_baselines(tmp_path), gates, {"fake": _runner()})
    assert [f.kind for f in report.findings] == ["tolerance"]


def test_no_frozen_baselines_passes_explicitly(tmp_path: Path) -> None:
    """FR-54: with nothing frozen the gate exits 0 and says so; it invents no baseline."""
    result = CliRunner().invoke(
        app, ["eval", "gate", "--baselines", str(tmp_path / "missing.json")]
    )
    assert result.exit_code == 0
    assert "no frozen baselines yet" in result.output
    empty = tmp_path / "empty.json"
    empty.write_text('{"version": 1, "entries": []}', encoding="utf-8")
    result = CliRunner().invoke(app, ["eval", "gate", "--baselines", str(empty)])
    assert result.exit_code == 0
    assert "no frozen baselines yet" in result.output


def test_cli_exit_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-54: exit 0 on an unchanged tree, 1 with the findings named when a metric regressed."""
    lock = tmp_path / "gates.lock"
    lock.write_text(f'sha256 = "{gates_hash(_gates(tmp_path))}"\n', encoding="utf-8")
    args = [
        "eval",
        "gate",
        "--lock",
        str(lock),
        "--baselines",
        str(_baselines(tmp_path)),
        "--gates",
        str(_gates(tmp_path)),
    ]
    monkeypatch.setitem(gate.REPLAY_RUNNERS, "fake", _runner())
    assert CliRunner().invoke(app, args).exit_code == 0
    monkeypatch.setitem(gate.REPLAY_RUNNERS, "fake", _runner(kappa=0.5))
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1
    assert "kappa" in result.output


def test_replay_runs_with_sockets_disabled() -> None:
    """NFR-9: while the gate runs, any attempt to open a connection raises."""
    with gate.sockets_disabled(), pytest.raises(gate.NetworkDisabledError):
        socket.create_connection(("127.0.0.1", 9))
    with gate.sockets_disabled(), pytest.raises(gate.NetworkDisabledError):
        socket.getaddrinfo("example.invalid", 80)
