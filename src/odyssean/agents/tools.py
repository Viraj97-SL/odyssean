"""Tool registry and the executor that enforces the allowlist (FR-35, T-60, T-61).

A tool is a registered object with Pydantic input and output models and a declared effect. Only
`read` and `propose` exist: there is no `write` effect to register. The allowlist is copied into
the executor when it is built, so it is enforced at call time by the code that runs tools; it is
not a flag the model, the registry or a later config edit can widen.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final, Literal, get_args

from pydantic import BaseModel, JsonValue, ValidationError

Effect = Literal["read", "propose"]
EFFECTS: Final = frozenset(get_args(Effect))
RefusalReason = Literal["not_allowed", "unknown_tool", "invalid_arguments"]


class ToolRegistryError(ValueError):
    """A tool could not be registered."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    effect: Effect
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    call: Callable[[BaseModel], Awaitable[BaseModel]]


def make_tool[A: BaseModel, R: BaseModel](
    name: str,
    description: str,
    effect: Effect,
    input_model: type[A],
    output_model: type[R],
    fn: Callable[[A], R | Awaitable[R]],
) -> Tool:
    """Build a `Tool` from a typed sync or async function."""
    if effect not in EFFECTS:
        raise ToolRegistryError(f"effect must be one of {sorted(EFFECTS)}, got {effect!r}")

    async def call(args: BaseModel) -> BaseModel:
        if not isinstance(args, input_model):
            raise ToolRegistryError("arguments were not validated with the tool's input model")
        result = fn(args)
        return await result if inspect.isawaitable(result) else result

    return Tool(name, description, effect, input_model, output_model, call)


class ToolRegistry:
    """Known tools by name. Registering a tool grants no agent access to it."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ToolRegistryError(f"tool {tool.name!r} is already registered")
        self._tools[tool.name] = tool

    def names(self) -> frozenset[str]:
        return frozenset(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def describe(self, names: Iterable[str]) -> list[dict[str, JsonValue]]:
        """Name, description, effect and argument schema of the named tools, for the prompt."""
        out: list[dict[str, JsonValue]] = []
        for name in sorted(names):
            tool = self._tools.get(name)
            if tool is not None:
                out.append(
                    {
                        "name": tool.name,
                        "description": tool.description,
                        "effect": tool.effect,
                        "arguments": tool.input_model.model_json_schema(),
                    }
                )
        return out


@dataclass(frozen=True)
class ToolOutcome:
    status: Literal["ok", "refused", "failed"]
    reason: str | None = None
    result: JsonValue = None


@dataclass(frozen=True)
class Refusal:
    tool: str
    reason: RefusalReason


@dataclass
class ToolExecutor:
    """Runs tools for one agent: only names in the allowlist, only schema-valid arguments."""

    registry: ToolRegistry
    allowed: frozenset[str]
    refusals: list[Refusal] = field(default_factory=list)

    def __init__(self, registry: ToolRegistry, allowed: Iterable[str]) -> None:
        self.registry = registry
        self.allowed = frozenset(allowed)  # a copy: later edits of the source cannot widen it
        self.refusals = []

    def _refuse(self, name: str, reason: RefusalReason) -> ToolOutcome:
        self.refusals.append(Refusal(name, reason))
        return ToolOutcome("refused", reason)

    async def execute(self, name: str, arguments: Mapping[str, object]) -> ToolOutcome:
        tool = self.registry.get(name)
        if tool is None:
            return self._refuse(name, "unknown_tool")
        if name not in self.allowed:
            return self._refuse(name, "not_allowed")
        try:
            args = tool.input_model.model_validate(dict(arguments))
        except ValidationError:
            return self._refuse(name, "invalid_arguments")
        try:
            output = tool.output_model.model_validate(
                (await tool.call(args)).model_dump(mode="json")
            )
        except Exception:  # noqa: BLE001 - any tool failure becomes a typed, message-free outcome
            return ToolOutcome("failed", "tool_error")
        return ToolOutcome("ok", None, output.model_dump(mode="json"))
