"""A provider failure is recorded as a fixed 'Class status=NNN' detail, never the body (FR-37)."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from agent_stubs import demo_registry
from discovery_helpers import LONDON, NOW, FakeAts, default_registry, greenhouse_payload
from odyssean.agents.discovery_verify import SourcesCheckVerifier
from odyssean.agents.loop import HandWrittenRuntime
from odyssean.agents.runtime import AgentSpec, RunCaps
from odyssean.cli import agent_discover, app
from odyssean.llm.protocol import LLMProviderError, LLMResponse
from odyssean.llm.status_hint import error_detail, hint_for_detail

BODY = "quota exceeded for project sk-secret-123"


class _StatusLLM:
    name = "status"
    enabled = True

    def __init__(self, status: int | None) -> None:
        self._status = status

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        raise LLMProviderError(BODY, status_code=self._status)


def _spec() -> AgentSpec:
    return AgentSpec(
        name="demo", instructions="Look.", allowed_tools=frozenset({"lookup"}), caps=RunCaps()
    )


def test_error_detail_adds_the_status_and_never_the_message() -> None:
    assert error_detail(LLMProviderError(BODY, status_code=429)) == "LLMProviderError status=429"
    assert error_detail(LLMProviderError(BODY)) == "LLMProviderError"
    assert error_detail(ValueError(BODY)) == "ValueError"


@pytest.mark.parametrize(
    ("status", "words"),
    [(429, "quota or rate limit"), (503, "overloaded"), (400, "key"), (401, "key"), (403, "key")],
)
def test_hint_is_fixed_for_common_statuses(status: int, words: str) -> None:
    hint = hint_for_detail(f"LLMProviderError status={status}")
    assert hint is not None
    assert words in hint
    assert hint_for_detail("LLMProviderError status=500") is None
    assert hint_for_detail(None) is None


async def test_hand_written_runtime_records_the_status(tmp_path: Path) -> None:
    result = await HandWrittenRuntime(_StatusLLM(429), demo_registry()).run(_spec(), {"goal": "x"})
    assert (result.outcome, result.detail) == ("error", "LLMProviderError status=429")


async def test_pydantic_ai_runtime_records_the_status() -> None:
    pytest.importorskip("pydantic_ai")
    from odyssean.agents.pydanticai_runtime import PydanticAIRuntime

    result = await PydanticAIRuntime(_StatusLLM(503), demo_registry()).run(_spec(), {"goal": "x"})
    assert (result.outcome, result.detail) == ("error", "LLMProviderError status=503")


def test_discover_cli_prints_the_detail_and_hint_but_not_the_body(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ODYSSEAN_LLM_INPUT_USD_PER_MTOK", "1.5")
    monkeypatch.setenv("ODYSSEAN_LLM_OUTPUT_USD_PER_MTOK", "7.5")
    fake = FakeAts({"larkspur": greenhouse_payload([LONDON], company_name="Larkspur AI")})
    monkeypatch.setattr(
        agent_discover,
        "_build_verifier",
        lambda settings: SourcesCheckVerifier(default_registry(), fake.http(), now=lambda: NOW),
    )
    monkeypatch.setattr(agent_discover, "_build_llm", lambda settings: _StatusLLM(429))
    seeds = tmp_path / "seeds.csv"
    seeds.write_text("name,ats_vendor,board_slug\nLarkspur AI,,\n", encoding="utf-8")
    args = [
        "agent", "discover", "run", "--candidates", str(seeds), "--recordings",
        str(tmp_path / "rec"), "--live", "--approve-usd", "1.0",
    ]  # fmt: skip
    done = CliRunner().invoke(app, args)
    assert done.exit_code == 0, done.output
    assert "detail: LLMProviderError status=429" in done.output
    assert "hint: quota or rate limit; wait, or check the plan's billing" in done.output
    assert "sk-secret" not in done.output
    assert "quota exceeded" not in done.output
