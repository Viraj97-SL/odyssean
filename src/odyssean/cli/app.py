"""The `odyssean` Typer application (FR-32)."""

from __future__ import annotations

import typer

from odyssean.cli.exit_codes import EXIT_HARD_FAILURE
from odyssean.cli.lazy import LazyEntry, LazyFeatureGatedGroup
from odyssean.config.logging import configure_logging
from odyssean.config.settings import load_settings

DISCLAIMER = (
    "Odyssean has no affiliation with any job source or employer and comes with no warranty. "
    "You are responsible for following each source's terms of service and the law that applies "
    "to you. Assisted apply never submits an application: you click Submit yourself."
)


def _entry(name: str, target: str, help_text: str) -> LazyEntry:
    return LazyEntry(name, f"odyssean.cli.{target}", help_text)


# Order is the order `odyssean --help` lists them. Help text is checked against the real commands
# by tests/unit/test_cli_lazy.py.
_ENTRIES = (
    _entry(
        "ingest",
        "pipeline:ingest",
        "Fetch postings into the raw layer (PII stripped) and normalise them.",
    ),
    _entry(
        "process", "pipeline:process", "Normalise, dedup and enrich from stored data (no network)."
    ),
    _entry("run", "pipeline:run", "Ingest and process (and, with --weekly, build the snapshot)."),
    _entry(
        "ui", "ui:ui", "Serve the local UI (CV, profile, matches, privacy). Stop it with Ctrl+C."
    ),
    _entry("db", "groups:db_app", "Create or upgrade the database schema."),
    _entry("sources", "sources:sources_app", "List, enable, disable and check sources."),
    _entry("employers", "groups:employers_app", "Manage the employer registry."),
    _entry("dedup", "groups:dedup_app", "Inspect duplicate merges."),
    _entry("snapshot", "snapshot:snapshot_app", "Build and send the weekly snapshot."),
    _entry("metrics", "metrics_group:metrics_app", "Evaluation harnesses and baseline metrics."),
    _entry("runs", "runs:runs_app", "Show past and running runs."),
    _entry("report", "report:report_app", "Run reports."),
    _entry("reference", "groups:reference_app", "Reference data status."),
    _entry("config", "snapshot:config_app", "Inspect configuration."),
    _entry("cv", "cv:cv_app", "Add, inspect, edit and delete your CV (stored locally)."),
    _entry("profile", "profile:profile_app", "Edit the skills and preferences on your profile."),
    _entry("match", "match:match_app", "Rank stored jobs against your CV and explain each match."),
    _entry(
        "privacy", "privacy:privacy_app", "Consent, redaction and what would be sent to a model."
    ),
    _entry("apply", "apply:apply_app", "Assisted apply (opt-in, M6)."),
    _entry("llm", "llm:llm_app", "Check the configured LLM provider."),
    _entry("mcp", "mcp:mcp_app", "Read-only MCP server over the job database."),
    _entry(
        "eval", "eval:eval_app", "Human labelling sets and experiment runs for the AI evaluations."
    ),
    _entry("agent", "agent:agent_app", "Review proposals made by agents."),
)


class OdysseanGroup(LazyFeatureGatedGroup):
    """The top-level group: every command and group below, imported on first use."""

    entries = _ENTRIES


app = typer.Typer(
    name="odyssean",
    cls=OdysseanGroup,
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
