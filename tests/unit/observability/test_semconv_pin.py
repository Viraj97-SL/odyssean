"""FR-27 (AC-27): GenAI attribute names live in one module and match a pinned list.

The OpenTelemetry GenAI conventions are in Development status, so names can change. This list
is the pinned set; a renamed constant fails here and the change is made on purpose, together with
the ADR-0013 version note.
"""

from __future__ import annotations

import pytest

from odyssean.observability import genai

PINNED = {
    "GEN_AI_OPERATION_NAME": "gen_ai.operation.name",
    "GEN_AI_PROVIDER_NAME": "gen_ai.provider.name",
    "GEN_AI_REQUEST_MODEL": "gen_ai.request.model",
    "GEN_AI_REQUEST_MAX_TOKENS": "gen_ai.request.max_tokens",
    "GEN_AI_RESPONSE_MODEL": "gen_ai.response.model",
    "GEN_AI_USAGE_INPUT_TOKENS": "gen_ai.usage.input_tokens",
    "GEN_AI_USAGE_OUTPUT_TOKENS": "gen_ai.usage.output_tokens",
    "GEN_AI_TOOL_NAME": "gen_ai.tool.name",
    "GEN_AI_TOOL_CALL_ID": "gen_ai.tool.call.id",
    "GEN_AI_TOOL_TYPE": "gen_ai.tool.type",
    "GEN_AI_AGENT_NAME": "gen_ai.agent.name",
    "GEN_AI_INPUT_MESSAGES": "gen_ai.input.messages",
    "GEN_AI_OUTPUT_MESSAGES": "gen_ai.output.messages",
    "ERROR_TYPE": "error.type",
    "OP_CHAT": "chat",
    "OP_EXECUTE_TOOL": "execute_tool",
    "OP_INVOKE_AGENT": "invoke_agent",
    "ODYSSEAN_PROMPT_HASH": "odyssean.prompt.hash",
    "ODYSSEAN_LLM_COST_USD": "odyssean.llm.cost_usd",
    "ODYSSEAN_LLM_CACHE_HIT": "odyssean.llm.cache_hit",
    "ODYSSEAN_OUTCOME": "odyssean.outcome",
    "ODYSSEAN_TOOL_ARGS_HASH": "odyssean.tool.args_hash",
    "ODYSSEAN_TOOL_RESULT_HASH": "odyssean.tool.result_hash",
    "ODYSSEAN_TOOL_DECISION": "odyssean.tool.decision",
}


def test_attribute_names_match_pinned_list() -> None:
    """FR-27: every name in the module equals the pinned list; none added or renamed silently."""
    assert genai.pinned_names() == PINNED


def test_version_is_pinned_and_status_recorded() -> None:
    assert genai.SEMCONV_STATUS == "Development"
    assert genai.SEMCONV_REFERENCE


def test_names_agree_with_the_installed_semconv_package() -> None:
    """The `gen_ai.*` names equal those of the installed opentelemetry-semantic-conventions.

    This checks against the package on this machine. The names were separately verified against
    the official semantic-conventions-genai v0.1.0 repository on 2026-12-17 (see `genai.py`).
    """
    incubating = pytest.importorskip(
        "opentelemetry.semconv._incubating.attributes.gen_ai_attributes"
    )
    error = pytest.importorskip("opentelemetry.semconv.attributes.error_attributes")
    theirs = {
        name: getattr(incubating, name)
        for name in PINNED
        if name.startswith("GEN_AI_") and hasattr(incubating, name)
    }
    assert theirs, "the installed package exposes none of the pinned names"
    for name, value in theirs.items():
        assert PINNED[name] == value
    assert PINNED["ERROR_TYPE"] == error.ERROR_TYPE
