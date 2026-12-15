"""Agent A, employer discovery: its spec, prompt and tool registry (FR-38, FR-39, FR-34).

The instructions are the versioned prompt file `discovery_agent.v1.md`. The allowlist is the
three discovery tools (plus `fetch_careers_page` only when that optional tool is enabled), so a
model cannot reach anything else however it is instructed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from odyssean.agents.discovery_propose import DiscoveryGate, propose_employer_tool
from odyssean.agents.discovery_tools import KnownEmployer, discovery_read_tools
from odyssean.agents.discovery_verify import BoardVerifier
from odyssean.agents.runtime import AgentSpec, RunCaps
from odyssean.agents.tools import Tool, ToolRegistry
from odyssean.prompts.loader import load_prompt

AGENT_NAME: Final = "discovery"
INSTRUCTIONS_FILE: Final = ("discovery_agent", 1)
CORE_TOOLS: Final = frozenset({"list_known_employers", "verify_board", "propose_employer"})
CAREERS_TOOL: Final = "fetch_careers_page"
SAFE_ARGUMENT_KEYS: Final = frozenset({"name", "ats_vendor", "board_slug", "url"})
DISCOVERY_CAPS: Final = RunCaps(max_steps=40, max_llm_calls=30, max_tool_calls=30)


def discovery_spec(*, careers_enabled: bool = False, caps: RunCaps | None = None) -> AgentSpec:
    name, version = INSTRUCTIONS_FILE
    allowed = CORE_TOOLS | ({CAREERS_TOOL} if careers_enabled else frozenset())
    return AgentSpec(
        name=AGENT_NAME,
        instructions=load_prompt(name, version).text,
        allowed_tools=allowed,
        caps=caps or DISCOVERY_CAPS,
        safe_argument_keys=SAFE_ARGUMENT_KEYS,
    )


def discovery_registry(
    known: Sequence[KnownEmployer],
    verifier: BoardVerifier,
    gate: DiscoveryGate,
    *,
    extra: Sequence[Tool] = (),
) -> ToolRegistry:
    """The discovery tools; `extra` carries optional ones such as `fetch_careers_page`."""
    registry = ToolRegistry()
    for tool in (*discovery_read_tools(known, verifier), propose_employer_tool(gate), *extra):
        registry.register(tool)
    return registry
