"""The analyst's `AgentSpec`: its prompt file, its four read tools and its caps (FR-35, FR-42)."""

from __future__ import annotations

from typing import Final

from odyssean.agents.runtime import AgentSpec, RunCaps
from odyssean.prompts.loader import Prompt, load_prompt

ANALYST_NAME: Final = "analyst"
PROMPT_NAME: Final = "analyst_commentary"
PROMPT_VERSION: Final = 1
ANALYST_TOOLS: Final = frozenset({"list_metrics", "get_metric", "compare_weeks", "calc"})
ANALYST_CAPS: Final = RunCaps(
    max_steps=24,
    max_llm_calls=20,
    max_tool_calls=18,
    max_tokens=80_000,
    max_cost_usd=0.25,
    max_wall_seconds=120.0,
)


def analyst_prompt() -> Prompt:
    return load_prompt(PROMPT_NAME, PROMPT_VERSION)


def analyst_spec() -> AgentSpec:
    """The analyst: instructions from the prompt file, tools limited to the four read tools."""
    return AgentSpec(
        name=ANALYST_NAME,
        instructions=analyst_prompt().text,
        allowed_tools=ANALYST_TOOLS,
        caps=ANALYST_CAPS,
        safe_argument_keys=frozenset({"week", "from_week", "to_week", "metric", "dimension"}),
    )
