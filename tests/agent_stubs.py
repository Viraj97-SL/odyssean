"""Scripted LLM clients and tools for agent runtime tests: no network, no keys (NFR-9)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Sequence

from pydantic import BaseModel, ConfigDict

from odyssean.agents.tools import ToolRegistry, make_tool
from odyssean.llm.protocol import LLMResponse


def tool_reply(tool: str, **arguments: object) -> str:
    return json.dumps({"tool": tool, "arguments": arguments})


def final_reply(**final: object) -> str:
    return json.dumps({"final": final})


class ScriptedLLM:
    """Answers from a script (the last reply repeats), recording every prompt it was sent."""

    enabled = True

    def __init__(
        self,
        replies: Sequence[str | Callable[[str], str]],
        *,
        tokens: int = 10,
        cost: float = 0.001,
        delay: float = 0.0,
        name: str = "scripted",
    ) -> None:
        self.name = name
        self.prompts: list[str] = []
        self._replies = list(replies)
        self._tokens = tokens
        self._cost = cost
        self._delay = delay

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        index = min(len(self.prompts), len(self._replies) - 1)
        self.prompts.append(prompt)
        if self._delay:
            await asyncio.sleep(self._delay)
        reply = self._replies[index]
        text = reply(prompt) if callable(reply) else reply
        return LLMResponse(
            text=text, input_tokens=self._tokens, output_tokens=self._tokens, cost_usd=self._cost
        )


class LookupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str


class LookupOut(BaseModel):
    text: str


class RecordArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str


class RecordOut(BaseModel):
    stored: bool


def demo_registry(
    page_text: str = "A careers page.", propose_log: list[str] | None = None
) -> ToolRegistry:
    """`lookup` (read) returns `page_text`; `propose_thing` (propose) appends to `propose_log`."""
    registry = ToolRegistry()
    registry.register(
        make_tool(
            "lookup",
            "Look a page up.",
            "read",
            LookupArgs,
            LookupOut,
            lambda a: LookupOut(text=page_text),
        )
    )
    log = propose_log if propose_log is not None else []

    def propose(args: RecordArgs) -> RecordOut:
        log.append(args.name)
        return RecordOut(stored=True)

    registry.register(
        make_tool("propose_thing", "Propose a thing.", "propose", RecordArgs, RecordOut, propose)
    )
    return registry
