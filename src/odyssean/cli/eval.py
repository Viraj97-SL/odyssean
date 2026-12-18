"""The `eval` command group (SPEC-005): sampling, labelling, freeze, verify and experiment runs."""

from __future__ import annotations

import typer

from odyssean.cli import (
    eval_export,
    eval_freeze,
    eval_freeze_results,
    eval_gate,
    eval_label,
    eval_report,
    eval_run,
    eval_sample,
)

eval_app = typer.Typer(
    help="Human labelling sets and experiment runs for the AI evaluations.", no_args_is_help=True
)
eval_app.add_typer(eval_label.label_app, name="label")
eval_app.command("freeze")(eval_freeze.freeze_command)
eval_app.command("verify")(eval_freeze.verify_command)
eval_app.command("freeze-results")(eval_freeze_results.freeze_results_command)
eval_app.command("sample")(eval_sample.sample_command)
eval_app.command("run")(eval_run.eval_run)
eval_app.command("export-metrics")(eval_export.export_metrics_command)
eval_app.command("gate")(eval_gate.gate_command)
eval_app.command("report")(eval_report.report_command)
