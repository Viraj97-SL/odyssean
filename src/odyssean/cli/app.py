"""The `odyssean` Typer application (FR-32)."""

from __future__ import annotations

import typer

from odyssean.cli import agent as agent_cli
from odyssean.cli import (
    apply,
    cv,
    groups,
    llm,
    match,
    mcp,
    pipeline,
    privacy,
    profile,
    runs,
    snapshot,
    sources,
    ui,
)
from odyssean.cli import eval as eval_cli
from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.cli.gating import FeatureGatedGroup
from odyssean.config.logging import configure_logging
from odyssean.config.settings import load_settings

DISCLAIMER = (
    "Odyssean has no affiliation with any job source or employer and comes with no warranty. "
    "You are responsible for following each source's terms of service and the law that applies "
    "to you. Assisted apply never submits an application: you click Submit yourself."
)

app = typer.Typer(
    name="odyssean",
    cls=FeatureGatedGroup,
    help="Self-hosted UK/London AI/ML job toolkit and weekly market snapshot.",
    epilog=DISCLAIMER,
    no_args_is_help=True,
    add_completion=False,
)


@app.callback()
def main() -> None:
    """Set up logging, then refuse to run while the CV tailoring flag is on (FR-36, a stub)."""
    settings = load_settings()
    configure_logging(settings.log_level, fmt=settings.log_format)
    if settings.features.cv_tailoring:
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
app.add_typer(runs.runs_app, name="runs")
groups.report_app.command("last")(pipeline.report_last)
app.add_typer(groups.report_app, name="report")
app.add_typer(groups.reference_app, name="reference")
app.add_typer(snapshot.config_app, name="config")
app.add_typer(cv.cv_app, name="cv")
app.add_typer(profile.profile_app, name="profile")
app.add_typer(match.match_app, name="match")
app.add_typer(privacy.privacy_app, name="privacy")
app.add_typer(apply.apply_app, name="apply")
app.add_typer(llm.llm_app, name="llm")
app.add_typer(mcp.mcp_app, name="mcp")
app.command("ui")(ui.ui)
app.add_typer(eval_cli.eval_app, name="eval")
app.add_typer(agent_cli.agent_app, name="agent")
