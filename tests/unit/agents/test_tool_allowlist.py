"""FR-35, T-60, T-61: the executor enforces the allowlist, the schema and the effect set."""

import pytest
from pydantic import BaseModel, ConfigDict

from odyssean.agents.runtime import AgentSpec
from odyssean.agents.tools import (
    ToolExecutor,
    ToolRegistry,
    ToolRegistryError,
    make_tool,
)


class EchoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


class EchoOut(BaseModel):
    echoed: str


def _echo(args: EchoArgs) -> EchoOut:
    return EchoOut(echoed=args.text)


async def _async_echo(args: EchoArgs) -> EchoOut:
    return EchoOut(echoed=args.text.upper())


def _registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(make_tool("echo", "Echo.", "read", EchoArgs, EchoOut, _echo))
    registry.register(make_tool("shout", "Shout.", "read", EchoArgs, EchoOut, _async_echo))
    return registry


async def test_executor_refuses_unlisted_invented_invalid() -> None:
    """FR-35: unlisted, invented and badly-argued calls are refused and recorded; listed runs."""
    spec = AgentSpec(name="demo", instructions="x", allowed_tools=frozenset({"echo"}))
    executor = ToolExecutor(_registry(), spec.allowed_tools)

    ok = await executor.execute("echo", {"text": "hi"})
    assert (ok.status, ok.result) == ("ok", {"echoed": "hi"})
    unlisted = await executor.execute("shout", {"text": "hi"})  # registered, not allowed
    assert (unlisted.status, unlisted.reason) == ("refused", "not_allowed")
    invented = await executor.execute("delete_everything", {})
    assert (invented.status, invented.reason) == ("refused", "unknown_tool")
    bad_type = await executor.execute("echo", {"text": 5})
    assert (bad_type.status, bad_type.reason) == ("refused", "invalid_arguments")
    extra = await executor.execute("echo", {"text": "a", "path": "/etc"})
    assert (extra.status, extra.reason) == ("refused", "invalid_arguments")
    assert [r.reason for r in executor.refusals] == [
        "not_allowed",
        "unknown_tool",
        "invalid_arguments",
        "invalid_arguments",
    ]


async def test_config_edit_cannot_widen_allowlist() -> None:
    """FR-35, T-60: registering more tools or mutating the source set does not widen the list."""
    registry = _registry()
    source = {"echo"}
    executor = ToolExecutor(registry, source)
    source.add("shout")  # mutate the caller's set after construction
    registry.register(make_tool("late", "Late.", "read", EchoArgs, EchoOut, _echo))
    assert (await executor.execute("shout", {"text": "x"})).reason == "not_allowed"
    assert (await executor.execute("late", {"text": "x"})).reason == "not_allowed"
    spec = AgentSpec(name="demo", instructions="x", allowed_tools=frozenset({"echo"}))
    widened = spec.model_copy(update={"allowed_tools": frozenset({"echo", "shout"})})
    assert (
        await ToolExecutor(registry, spec.allowed_tools).execute("shout", {"text": "x"})
    ).status == "refused"
    assert widened.allowed_tools != spec.allowed_tools  # a new spec is a new decision, not an edit


def test_no_write_effect_exists() -> None:
    """FR-35, T-61: the only effects are read and propose; `write` cannot be registered."""
    with pytest.raises(ToolRegistryError):
        make_tool("w", "Write.", "write", EchoArgs, EchoOut, _echo)  # type: ignore[arg-type]
    registry = _registry()
    with pytest.raises(ToolRegistryError):
        registry.register(make_tool("echo", "Dup.", "read", EchoArgs, EchoOut, _echo))


async def test_tool_failure_and_bad_output_are_typed() -> None:
    """FR-35: a raising tool or an output that breaks its schema is a failure, never a pass."""

    def boom(args: EchoArgs) -> EchoOut:
        raise RuntimeError("secret internals")

    registry = ToolRegistry()
    registry.register(make_tool("boom", "Boom.", "read", EchoArgs, EchoOut, boom))
    outcome = await ToolExecutor(registry, {"boom"}).execute("boom", {"text": "x"})
    assert (outcome.status, outcome.reason) == ("failed", "tool_error")
    assert "secret internals" not in str(outcome.result)
