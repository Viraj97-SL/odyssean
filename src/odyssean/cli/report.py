"""The `report` group: `last` lives in the pipeline module, so it is attached here, on demand."""

from __future__ import annotations

from odyssean.cli.groups import report_app
from odyssean.cli.pipeline import report_last

report_app.command("last")(report_last)

__all__ = ["report_app"]
