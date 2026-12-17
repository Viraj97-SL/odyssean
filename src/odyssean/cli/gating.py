"""Feature-gated command groups (FR-37).

The CV matching groups are only listed and runnable while `features.cv_matching` is true. The
flag is read when the command line is resolved, not at import, so configuration errors still
surface through the normal path and tests can toggle it with the environment.
"""

from __future__ import annotations

from typing import Final

from typer import _click
from typer.core import TyperGroup

from odyssean.config.settings import load_settings

GATED_GROUPS: Final = ("cv", "profile", "match", "privacy", "ui")


class FeatureGatedGroup(TyperGroup):
    """A Typer group that hides `GATED_GROUPS` unless `features.cv_matching` is on."""

    def _visible(self, name: str) -> bool:
        if name not in GATED_GROUPS:
            return True
        features = load_settings().features
        return features.cv_matching or (name == "ui" and features.labelling)

    def list_commands(self, ctx: _click.Context) -> list[str]:
        return [name for name in super().list_commands(ctx) if self._visible(name)]

    def get_command(self, ctx: _click.Context, cmd_name: str) -> _click.Command | None:
        return super().get_command(ctx, cmd_name) if self._visible(cmd_name) else None
