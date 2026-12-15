"""Lazy command groups for the `odyssean` application (FR-51, NFR-6).

Each top-level command or group is registered as a `module:attribute` string plus a static one-line
help, so `odyssean run` or `odyssean snapshot` imports only the module it needs and never the agent,
MCP, prompt, evaluation, LLM, CV, apply or UI code. This is Click's lazy-group pattern, layered on
`FeatureGatedGroup`, so the feature flags still decide what is listed and runnable. A test compares
every static help line with the real command's help, so the two cannot drift apart.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar

import typer
import typer.main
from typer import _click
from typer.core import TyperCommand

from odyssean.cli.gating import FeatureGatedGroup


@dataclass(frozen=True)
class LazyEntry:
    """One top-level command or group: where it lives and the help shown without importing it."""

    name: str
    target: str  # "package.module:attribute", a Typer app (group) or a function (command)
    help: str


class LazyFeatureGatedGroup(FeatureGatedGroup):
    """A feature-gated group whose commands are imported on first use."""

    entries: ClassVar[tuple[LazyEntry, ...]] = ()

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._loaded: dict[str, _click.Command] = {}
        self._listing = False

    def list_commands(self, ctx: _click.Context) -> list[str]:
        names = [*super().list_commands(ctx), *(e.name for e in self.entries)]
        return [name for name in names if self._visible(name)]

    def get_command(self, ctx: _click.Context, cmd_name: str) -> _click.Command | None:
        entry = next((e for e in self.entries if e.name == cmd_name), None)
        if entry is None:
            return super().get_command(ctx, cmd_name)
        if not self._visible(cmd_name):
            return None
        if self._listing:
            return TyperCommand(name=entry.name, help=entry.help)
        if cmd_name not in self._loaded:
            self._loaded[cmd_name] = _load(entry)
        return self._loaded[cmd_name]

    def format_help(self, ctx: _click.Context, formatter: _click.HelpFormatter) -> None:
        """List the commands from their static help, without importing any of them."""
        self._listing = True
        try:
            super().format_help(ctx, formatter)
        finally:
            self._listing = False


def _load(entry: LazyEntry) -> _click.Command:
    module_name, _, attribute = entry.target.partition(":")
    target: object = getattr(importlib.import_module(module_name), attribute)
    if isinstance(target, typer.Typer):
        command: _click.Command = typer.main.get_group(target)
    else:
        assert callable(target)  # noqa: S101 (a registry typo, caught by the tests)
        command = _function_command(entry.name, target)
    command.name = entry.name
    return command


def _function_command(name: str, function: Callable[..., object]) -> _click.Command:
    holder = typer.Typer(add_completion=False)
    holder.command(name)(function)
    return typer.main.get_command(holder)
