"""The `eval` command group (SPEC-005): sampling, labelling, freeze and verify."""

from __future__ import annotations

import typer

from odyssean.cli import eval_label

eval_app = typer.Typer(help="Human labelling sets for the AI evaluations.", no_args_is_help=True)
eval_app.add_typer(eval_label.label_app, name="label")
