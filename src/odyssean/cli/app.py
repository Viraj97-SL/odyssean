"""The `odyssean` Typer application (FR-32)."""

from __future__ import annotations

import typer

from odyssean.cli import cv, groups, match, pipeline, privacy, profile, snapshot, sources, ui
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.cli.gating import FeatureGatedGroup
from odyssean.config.settings import load_settings

app = typer.Typer(
    name="odyssean",
    cls=FeatureGatedGroup,
    help="Self-hosted UK/London AI/ML job toolkit and weekly market snapshot.",
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def main() -> None:
    """Refuse to run while the CV tailoring flag is on: it is a stub in this version (FR-36)."""
    if load_settings().features.cv_tailoring:
        typer.echo(
            "error: features.cv_tailoring is not implemented in this version; unset it.",
            err=True,
        )
        raise typer.Exit(EXIT_HARD_FAILURE)


app.add_typer(groups.db_app, name="db")
app.add_typer(sources.sources_app, name="sources")
app.add_typer(groups.employers_app, name="employers")
app.command("ingest")(pipeline.ingest)
app.command("process")(pipeline.process)
app.command("run")(pipeline.run)
app.add_typer(groups.dedup_app, name="dedup")
app.add_typer(snapshot.snapshot_app, name="snapshot")
app.add_typer(groups.metrics_app, name="metrics")
groups.report_app.command("last")(pipeline.report_last)
app.add_typer(groups.report_app, name="report")
app.add_typer(groups.reference_app, name="reference")
app.add_typer(snapshot.config_app, name="config")
app.add_typer(cv.cv_app, name="cv")
app.add_typer(profile.profile_app, name="profile")
app.add_typer(match.match_app, name="match")
app.add_typer(privacy.privacy_app, name="privacy")
app.command("ui")(ui.ui)
