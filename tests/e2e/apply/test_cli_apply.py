"""FR-27 (AC-27), FR-26, FR-2, FR-8, FR-20, FR-23, FR-24 (A55): the `apply` CLI group end to end.

Every test runs against a throwaway data directory. The flow test drives the commands against the
localhost mock ATS only, through headless Chromium; the schema, the posting fetch and the browser
come from an injected `ApplyEnvironment`, so nothing here reaches a real ATS. The CLI has no
submit command, so the server must record no POST at all.
"""

import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from apply_harness import (  # noqa: F401 - fixtures `page` and `server`
    ats_page,
    ats_server,
    human_click_submit,
    human_fill_required,
)
from cvgen.generate import write_persona
from sqlalchemy import update
from typer.testing import CliRunner

from mock_ats import MockAtsServer
from odyssean.apply.ack import NOTICE_VERSION, AckStore
from odyssean.apply.adapters.greenhouse import GreenhouseAdapter
from odyssean.apply.adapters.registry import AdapterRegistry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.models import FormField, FormSchema
from odyssean.apply.open import BrowserSession
from odyssean.apply.preconditions import PostingPage
from odyssean.apply.store.migrate import open_apply_store
from odyssean.cli import EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL, EXIT_USAGE, app
from odyssean.cli import apply as cli_apply
from odyssean.config.settings import Settings, load_settings
from odyssean.metrics.personas import PERSONAS
from odyssean.services import apply_env
from odyssean.services import cv as cv_service
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job as job_table
from snapshot_helpers import seed_jobs

runner = CliRunner()
JOB_ID = "job-gh01"
SUBCOMMANDS = [
    "plan",
    "approve",
    "open",
    "status",
    "list",
    "outcome",
    "audit",
    "mark-submitted",
    "abandon",
    "doctor",
]
ARGS_BY_COMMAND = {
    "plan": ["plan", JOB_ID],
    "approve": ["approve", "app-x", "--yes"],
    "open": ["open", "app-x", "--fill"],
    "status": ["status", "app-x"],
    "list": ["list"],
    "outcome": ["outcome", "app-x", "interview"],
    "audit": ["audit", "app-x"],
    "mark-submitted": ["mark-submitted", "app-x", "--yes"],
    "abandon": ["abandon", "app-x", "--yes"],
}


class LocalGreenhouse(GreenhouseAdapter):
    """The Greenhouse adapter, claiming the localhost mock server's host (tests only)."""

    hosts = ("127.0.0.1",)


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "data"
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(directory))
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")
    monkeypatch.chdir(tmp_path)
    return directory


def _acknowledge() -> None:
    engine = open_apply_store(load_settings())
    try:
        AckStore(engine).acknowledge(NOTICE_VERSION)
    finally:
        engine.dispose()


def _run(*args: str, input_text: str | None = None) -> Any:
    return runner.invoke(app, ["apply", *args], input=input_text)


def test_help_and_exit_codes(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-27, AC-26, AC-2, AC-8: every command has help; refusals exit 3, bad input exits 1 or 2."""
    group_help = _run("--help")
    assert group_help.exit_code == 0
    for name in SUBCOMMANDS:
        assert name in group_help.output
        assert _run(name, "--help").exit_code == 0, name
    assert _run("submit").exit_code == EXIT_USAGE  # there is no submit command

    for name, args in ARGS_BY_COMMAND.items():  # the feature flag is off by default
        off = _run(*args)
        assert off.exit_code == EXIT_POLICY_REFUSAL, name
        assert "feature disabled" in off.output, name
    assert not data_dir.exists()  # a disabled feature touches nothing

    monkeypatch.setenv("ODYSSEAN_FEATURES_ASSISTED_APPLY", "true")
    for name, args in ARGS_BY_COMMAND.items():  # no acknowledgement, and the run is not a terminal
        refused = _run(*args)
        assert refused.exit_code == EXIT_POLICY_REFUSAL, name
        assert "acknowledge" in refused.output, name

    _acknowledge()
    assert _run("open", "app-x").exit_code == EXIT_POLICY_REFUSAL  # no --fill: refused (AC-2)
    assert _run("plan", JOB_ID, "--daily-cap", "99").exit_code == EXIT_USAGE  # caps: config only
    for name in ("status", "approve", "outcome", "audit", "mark-submitted", "abandon", "open"):
        unknown = _run(*ARGS_BY_COMMAND[name])
        assert unknown.exit_code in (EXIT_HARD_FAILURE, EXIT_POLICY_REFUSAL), name
    assert _run("status", "app-x").exit_code == EXIT_HARD_FAILURE
    assert _run("plan", JOB_ID).exit_code == EXIT_HARD_FAILURE  # no such job yet
    listed = _run("list")
    assert listed.exit_code == 0
    assert "no applications" in listed.output.lower()


@pytest.fixture
def stack(
    data_dir: Path, server: MockAtsServer, page: Any, monkeypatch: pytest.MonkeyPatch
) -> Iterator[MockAtsServer]:
    """A CV, a job pointing at mock form gh01, and an environment that never leaves localhost."""
    server.clear()
    monkeypatch.setenv("ODYSSEAN_FEATURES_ASSISTED_APPLY", "true")
    settings = load_settings()
    cv_service.add_cv_file(settings, write_persona(PERSONAS[0], data_dir.parent / "persona").pdf)
    jobs = create_db_engine(settings)
    seed_jobs(jobs, [{"job_id": JOB_ID, "company_name": "Northwind Ltd"}])
    with jobs.begin() as conn:
        conn.execute(
            update(job_table)
            .where(job_table.c.job_id == JOB_ID)
            .values(apply_url=server.url_for("greenhouse", "gh01"))
        )
    jobs.dispose()
    _acknowledge()
    truth = server._server.truth("greenhouse", "gh01")
    schema = FormSchema(
        ats="greenhouse",
        fields=[
            FormField(
                field_id=f.name,
                label=f.label,
                kind=f.control,  # type: ignore[arg-type]
                required=f.required,
            )
            for f in truth.fields
        ],
    )

    async def _load() -> FormSchema:
        return schema

    async def _open(url: str) -> PostingPage:
        return PostingPage("Machine Learning Engineer", "We are hiring.")

    def _factory(settings: Settings, apply_settings: Any) -> apply_env.ApplyEnvironment:
        return apply_env.ApplyEnvironment(
            registry=AdapterRegistry([LocalGreenhouse()]),
            allowlist=Allowlist([], localhost_harness=True),
            opener=lambda spec: BrowserSession(page, lambda: None),
            schema_loader=lambda adapter, url: _load,
            fetch_posting=_open,
            wait_for_user=lambda session, tick: None,
            harness_headless=True,
        )

    monkeypatch.setattr(cli_apply, "build_environment", _factory)
    yield server
    server.clear()


def _application_id(output: str) -> str:
    found = re.search(r"application id: (\S+)", output)
    assert found, output
    return found.group(1)


@pytest.mark.browser
@pytest.mark.enable_socket
def test_full_flow_against_the_mock_server(stack: MockAtsServer, page: Any) -> None:
    """AC-27, AC-2, AC-20, AC-23, AC-24: plan, approve, open, track; nothing is ever submitted."""
    planned = _run("plan", JOB_ID)
    assert planned.exit_code == 0, planned.output
    app_id = _application_id(planned.output)
    assert "[READY]" in planned.output  # the review pack is printed
    assert stack.posts() == []

    refused = _run("open", app_id, "--fill")  # no approval yet
    assert refused.exit_code == EXIT_POLICY_REFUSAL
    assert "approve" in refused.output.lower()

    edited = _run("approve", app_id, "--edit", "job_application[phone]=+44 7700 900999", "--yes")
    assert edited.exit_code == 0, edited.output

    opened = _run("open", app_id, "--fill")
    assert opened.exit_code == 0, opened.output
    assert "filled_awaiting_user" in opened.output
    assert str(page.input_value('[name="job_application[phone]"]')) == "+44 7700 900999"
    assert stack.posts() == []  # the tool never submits

    again = _run("plan", JOB_ID)  # the application is in flight now: the duplicate guard stops it
    assert again.exit_code == EXIT_POLICY_REFUSAL
    assert "already exists" in again.output.lower()

    assert "filled_awaiting_user" in _run("status", app_id).output
    assert app_id in _run("list").output
    assert "filled_awaiting_user" in _run("list", "--funnel").output
    audit = _run("audit", app_id)
    assert audit.exit_code == 0
    assert "approval" in audit.output
    assert "ok" in _run("audit", app_id, "verify").output.lower()

    early = _run("outcome", app_id, "interview")  # nothing was submitted yet
    assert early.exit_code == EXIT_HARD_FAILURE
    attested = _run("mark-submitted", app_id, "--yes")
    assert attested.exit_code == 0
    assert "user_attested" in attested.output
    assert _run("outcome", app_id, "interview").exit_code == 0
    assert "interview" in _run("list").output

    second = _run("plan", JOB_ID, "--override-duplicate", input_text="y\n")
    assert second.exit_code == 0, second.output
    second_id = _application_id(second.output)
    assert _run("abandon", second_id, "--yes").exit_code == 0
    assert "abandoned" in _run("status", second_id).output
    assert stack.posts() == []


@pytest.mark.browser
@pytest.mark.enable_socket
def test_open_records_confirmation_evidence_without_mark_submitted(
    stack: MockAtsServer, page: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """FR-23, AC-23, G3 (A37 wiring): the user's own Submit is observed and recorded.

    The harness plays the human inside `wait_for_user` and clicks Submit; the tool only watches.
    Before that click the server has seen no POST, and afterwards exactly the harness's one.
    """
    import dataclasses

    app_id = _application_id(_run("plan", JOB_ID).output)
    assert _run("approve", app_id, "--yes").exit_code == 0
    cv = tmp_path / "cv.pdf"
    cv.write_bytes(b"%PDF-1.4 synthetic")
    posts_before_click: list[int] = []

    def human(session: Any, tick: Any) -> None:
        posts_before_click.append(len(stack.posts()))
        tick()  # looking at the filled, unsubmitted form proves nothing
        human_fill_required(session.page, stack, "greenhouse", "gh01", cv)
        human_click_submit(session.page)
        tick()

    original = cli_apply.build_environment

    def with_human(settings: Settings, apply_settings: Any) -> apply_env.ApplyEnvironment:
        return dataclasses.replace(original(settings, apply_settings), wait_for_user=human)

    monkeypatch.setattr(cli_apply, "build_environment", with_human)
    opened = _run("open", app_id, "--fill")
    assert opened.exit_code == 0, opened.output
    assert posts_before_click == [0]  # the tool never submitted
    assert len(stack.posts()) == 1  # only the harness (the user) did
    status = _run("status", app_id).output
    assert "confirmed" in status
    assert "user_attested" not in status
    trail = _run("audit", app_id).output
    assert "confirmation_evidence" in trail
    assert "ok" in _run("audit", app_id, "verify").output.lower()


def test_consent_refusal_exits_3_with_a_clear_message(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC-16: a configured cloud adapter without consent is a policy refusal (exit code 3)."""
    from contextlib import contextmanager

    from odyssean.privacy.consent import ConsentRefusedError
    from odyssean.services import apply as service

    @contextmanager
    def refusing(*_args: object, **_kwargs: object) -> Iterator[None]:
        raise ConsentRefusedError("gemini", "non_interactive")
        yield

    monkeypatch.setattr(service, "apply_session", refusing)
    result = _run("plan", JOB_ID)
    assert result.exit_code == EXIT_POLICY_REFUSAL
    assert "gemini" in result.output
