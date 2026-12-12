"""The `atalanta` Typer application (FR-32)."""

from __future__ import annotations

import typer

from atalanta.cli import groups, pipeline, snapshot

app = typer.Typer(
    name="atalanta",
    help="Self-hosted UK/London AI/ML job toolkit and weekly market snapshot.",
    no_args_is_help=True,
    add_completion=False,
)

app.add_typer(groups.db_app, name="db")
app.add_typer(groups.sources_app, name="sources")
app.add_typer(groups.employers_app, name="employers")
app.command("ingest")(pipeline.ingest)
app.command("process")(pipeline.process)
app.command("run")(pipeline.run)
app.add_typer(groups.dedup_app, name="dedup")
app.add_typer(snapshot.snapshot_app, name="snapshot")
app.add_typer(groups.metrics_app, name="metrics")
app.add_typer(groups.report_app, name="report")
app.add_typer(groups.reference_app, name="reference")
app.add_typer(snapshot.config_app, name="config")
