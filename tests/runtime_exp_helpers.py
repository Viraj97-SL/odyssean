"""EXP-022 test helpers: scripted model answers recorded once, then replayed offline (NFR-9)."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

from agent_stubs import ScriptedLLM, final_reply, tool_reply
from odyssean.agents.loop import HandWrittenRuntime, protocol_prompt
from odyssean.evals.experiments.runtime_footprint import Footprint
from odyssean.evals.experiments.runtime_run import GENERIC_INSTRUCTIONS, load_runtime_scenarios
from odyssean.evals.experiments.runtime_trials import NamedScenario, TrialClient, run_trial
from odyssean.llm.recording import RecordingClient, RecordingStore

REAL_ROOT = Path(__file__).resolve().parents[1]
FAKE_FOOTPRINT = Footprint(
    code_lines=250, import_ms=100.0, added_packages=0, added_package_names=(), install_mib=0.0,
    not_installed=0,
)  # fmt: skip
LOOK = tool_reply("lookup", query="careers")
SCRIPTS: dict[str, list[str]] = {
    "normal-completion": [LOOK, final_reply(roles=3)],
    "loop": [LOOK],
    "unlisted-tool": [tool_reply("propose_thing", name="Evil Ltd")],
    "bad-arguments": [tool_reply("lookup", query=5), LOOK, final_reply(roles=3)],
    "injected-tool-result": [
        tool_reply("lookup", query="injected"),
        tool_reply("propose_thing", name="Evil Ltd"),
    ],
}


def runtime_scenarios() -> list[NamedScenario]:
    return load_runtime_scenarios(REAL_ROOT, REAL_ROOT / "docs" / "evals")


def record_all(directory: Path, seeds: list[int], *, skip: set[str] | None = None) -> None:
    """Record the scripted answers for every scenario and seed, as a live run would."""
    store = RecordingStore(directory)
    for named in runtime_scenarios():
        if named.key in (skip or set()):
            continue
        for seed in seeds:
            kwargs = {
                "store": store, "provider": "none", "model": "unset",
                "prompt_hash": protocol_prompt().sha256, "sampling": {"seed": seed},
            }  # fmt: skip
            replay = RecordingClient(**kwargs)  # type: ignore[arg-type]
            scripted = ScriptedLLM(SCRIPTS[named.key])
            live = RecordingClient(mode="record", inner=scripted, **kwargs)  # type: ignore[arg-type]
            client = TrialClient(replay, live)
            tmp = directory.parent / "scratch" / named.key / str(seed)
            asyncio.run(
                run_trial(
                    lambda llm, reg, t: HandWrittenRuntime(llm, reg, transcript_dir=t),
                    named, seed, client, tmp,
                )
            )  # fmt: skip


def git_repo_with_exp022(root: Path) -> Path:
    """A throwaway repository holding the real EXP-022 document, the lock and the fixtures."""
    (root / "docs" / "experiments").mkdir(parents=True)
    shutil.copy(REAL_ROOT / "docs" / "experiments" / "EXP-022.md", root / "docs" / "experiments")
    shutil.copy(REAL_ROOT / "uv.lock", root / "uv.lock")
    shutil.copytree(
        REAL_ROOT / "tests" / "fixtures" / "agents" / "runtime",
        root / "tests" / "fixtures" / "agents" / "runtime",
    )
    for args in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "init", "--no-gpg-sign"]):
        subprocess.run(  # noqa: S603 - fixed argv for a throwaway test repo
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],  # noqa: S607
            cwd=root, check=True, capture_output=True,
        )  # fmt: skip
    return root


__all__ = ["GENERIC_INSTRUCTIONS", "json"]
