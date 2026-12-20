"""FR-32, AC-32, C79: every UI route has a CLI command, and both call the same service function.

The route table below is checked against the live app, so a new route fails this test until it is
mapped. A spy replaces the service function; the UI route and the CLI command must each reach it.
"""

import importlib
import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import typer.main
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from odyssean.apply.ack import NOTICE_VERSION, AckStore
from odyssean.apply.store.migrate import open_apply_store
from odyssean.cli import app as cli_app
from odyssean.config.settings import Settings, UISettings
from odyssean.ui.app import create_app
from ui_helpers import csrf_token

BASE = "http://127.0.0.1:8765"
PDF = b"%PDF-1.4 synthetic"


class ReachedError(Exception):
    """Raised by the spy so nothing after the service call runs."""


@dataclass(frozen=True)
class Case:
    route: str  # the route's path template
    path: str  # a concrete URL for it
    form: dict[str, str]
    cli: tuple[str, ...]
    target: str  # "module:function" both paths must reach
    upload: bool = False
    cli_target: str | None = None  # when the CLI reaches it through a different import
    cli_stubs: tuple[str, ...] = ()  # read-only service calls the CLI makes before the target

    @property
    def id(self) -> str:
        return f"{self.route} -> odyssean {' '.join(self.cli)}"


CASES = [
    Case("/cv", "/cv", {}, ("cv", "add", "{pdf}"), "odyssean.services.cv:add_cv_file", upload=True),
    Case(
        "/cv/delete",
        "/cv/delete",
        {"confirm": "yes"},
        ("cv", "delete", "--yes"),
        "odyssean.services.cv:delete_cv_everywhere",
    ),
    Case(
        "/profile/skills/add",
        "/profile/skills/add",
        {"label": "Rust"},
        ("profile", "skills", "add", "Rust"),
        "odyssean.services.profile:add_user_skill",
    ),
    Case(
        "/profile/skills/remove",
        "/profile/skills/remove",
        {"label": "Rust"},
        ("profile", "skills", "remove", "Rust"),
        "odyssean.services.profile:remove_user_skill",
    ),
    Case(
        "/profile/roles/remove",
        "/profile/roles/remove",
        {"index": "0"},
        ("cv", "edit", "--remove-role", "0"),
        "odyssean.services.cv:edit_profile",
    ),
    Case(
        "/profile/education/remove",
        "/profile/education/remove",
        {"index": "0"},
        ("cv", "edit", "--remove-education", "0"),
        "odyssean.services.cv:edit_profile",
    ),
    Case(
        "/profile/prefs",
        "/profile/prefs",
        {"locations": "London"},
        ("profile", "prefs", "set", "--location", "London"),
        "odyssean.services.profile:update_preferences",
    ),
    Case(
        "/matches/run", "/matches/run", {}, ("match", "run"), "odyssean.services.match:run_matching"
    ),
    Case(
        "/matches/mark",
        "/matches/mark",
        {"job_id": "j1", "mark": "dismissed"},
        ("match", "dismiss", "j1"),
        "odyssean.services.match:mark_job",
    ),
    Case(
        "/matches/mark",
        "/matches/mark",
        {"job_id": "j1", "mark": "saved"},
        ("match", "save", "j1"),
        "odyssean.services.match:mark_job",
    ),
    Case(
        "/matches/mark",
        "/matches/mark",
        {"job_id": "j1", "mark": "clear"},
        ("match", "unmark", "j1"),
        "odyssean.services.match:mark_job",
    ),
    Case(
        "/privacy/consent/{provider}",
        "/privacy/consent/gemini",
        {"confirm": "yes"},
        ("privacy", "consent", "gemini"),
        "odyssean.services.privacy:grant_consent",
    ),
    Case(
        "/privacy/revoke/{provider}",
        "/privacy/revoke/gemini",
        {},
        ("privacy", "revoke", "gemini"),
        "odyssean.services.privacy:revoke_consent",
    ),
    Case(
        "/apply/approvals/{application_id}/approve",
        "/apply/approvals/app-1/approve",
        {},
        ("apply", "approve", "app-1", "--yes"),
        "odyssean.services.apply:approve_application",
        cli_stubs=("odyssean.services.apply:review_pack",),
    ),
    Case(
        "/apply/approvals/{application_id}/reject-field",
        "/apply/approvals/app-1/reject-field",
        {"field_id": "why_us"},
        ("apply", "approve", "app-1", "--reject", "why_us", "--yes"),
        "odyssean.services.apply:revise_plan",
    ),
    Case(
        "/apply/approvals/{application_id}/reject",
        "/apply/approvals/app-1/reject",
        {},
        ("apply", "abandon", "app-1", "--yes"),
        "odyssean.services.apply:abandon_application",
    ),
    # SPEC-006 FR-1 to FR-5: the steps that used to need a terminal.
    Case(
        "/apply/notice",
        "/apply/notice",
        {},
        ("apply", "ack", "--yes"),
        "odyssean.services.apply:acknowledge_notice",
    ),
    Case(
        "/apply/plan",
        "/apply/plan",
        {"job_id": "j1"},
        ("apply", "plan", "j1"),
        "odyssean.services.apply:plan_job",
    ),
    Case(
        "/apply/approvals/{application_id}/edit-field",
        "/apply/approvals/app-1/edit-field",
        {"field_id": "why_us", "value": "mine"},
        ("apply", "approve", "app-1", "--edit", "why_us=mine", "--yes"),
        "odyssean.services.apply:revise_plan",
    ),
    # The UI cannot block a request on an open browser, so its entry point is the worker-thread
    # starter; that starter runs `run_open_session`, the function the CLI calls directly
    # (tests/e2e/ui/test_approval_queue.py proves the worker reaches it).
    Case(
        "/apply/approvals/{application_id}/open",
        "/apply/approvals/app-1/open",
        {},
        ("apply", "open", "app-1", "--fill"),
        "odyssean.services.apply_fill:start_fill",
        cli_target="odyssean.services.apply:run_open_session",
    ),
    Case(
        "/apply/approvals/{application_id}/mark-submitted",
        "/apply/approvals/app-1/mark-submitted",
        {},
        ("apply", "mark-submitted", "app-1", "--yes"),
        "odyssean.services.apply:attest_submitted",
    ),
    Case(
        "/apply/approvals/{application_id}/outcome",
        "/apply/approvals/app-1/outcome",
        {"result": "interview"},
        ("apply", "outcome", "app-1", "interview"),
        "odyssean.services.apply:set_outcome",
    ),
    # SPEC-006 FR-10: a supervisor run starts from the UI or the terminal.
    Case(
        "/apply/runs",
        "/apply/runs",
        {"job_ids": "j1", "max_tier": "1"},
        ("apply", "run", "j1", "--max-tier", "1"),
        "odyssean.services.apply_run:run_jobs",
    ),
    Case(
        "/label/{set_name}",
        "/label/postings",
        {"item_id": "item-0", "action": "skip"},
        ("eval", "label", "set", "postings", "item-0", "--skip"),
        "odyssean.evals.service:save_label",
    ),
]

# The validate-only upload check (C74) stores nothing; the CLI `cv add` runs the same validation.
VALIDATE_ONLY = Case(
    "/cv/upload", "/cv/upload", {}, ("cv", "add", "{pdf}"),
    "odyssean.ui.uploads:validate_cv", upload=True, cli_target="odyssean.cv.ingest:validate_cv",
)  # fmt: skip

# Read-only pages and the CLI command that shows the same thing.
READ_ROUTES: dict[str, tuple[str, ...]] = {
    "/cv": ("cv", "show"),
    "/profile": ("cv", "show"),
    "/matches": ("match", "list"),
    "/jobs/{job_id:path}": ("match", "explain"),
    "/privacy": ("privacy", "status"),
    "/privacy/consent/{provider}": ("privacy", "consent"),
    "/": ("--help",),
    "/apply/notice": ("apply", "ack"),
    "/apply/approvals": ("apply", "list"),
    "/apply/approvals/{application_id}": ("apply", "status"),
    "/apply/approvals/{application_id}/audit": ("apply", "audit"),
    "/apply/runs": ("apply", "runs"),
    "/apply/runs/{run_id}": ("apply", "run-show"),
    "/label": ("eval", "label", "status"),
    "/label/{set_name}": ("eval", "label", "show"),
}

runner = CliRunner()


def _flatten(routes: Iterable[Any]) -> Iterator[APIRoute]:
    """Route objects, looking inside included routers (these routers have no prefix)."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):
            yield from _flatten(route.original_router.routes)


def _routes(method: str) -> set[str]:
    app = create_app(UISettings())
    return {r.path for r in _flatten(app.routes) if method in (r.methods or set())}


def _resolve(target: str) -> tuple[Any, str]:
    module_name, name = target.split(":")
    return importlib.import_module(module_name), name


def _cli_resolves(words: tuple[str, ...]) -> bool:
    command: Any = typer.main.get_command(cli_app)
    ctx = typer.Context(command)
    for word in words:
        if word.startswith("-") or word.startswith("{"):
            continue
        if not hasattr(command, "get_command"):
            return True  # a leaf command: what follows are its arguments
        command = command.get_command(ctx, word)
        if command is None:
            return False
        ctx = typer.Context(command)
    return True


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ODYSSEAN_FEATURES_CV_MATCHING", "true")
    monkeypatch.setenv("ODYSSEAN_FEATURES_ASSISTED_APPLY", "true")
    monkeypatch.setenv("ODYSSEAN_DATA_DIR", str(tmp_path / "data"))


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        features={"assisted_apply": True, "labelling": True},
    )
    engine = open_apply_store(settings)  # the responsible-use notice, acknowledged for both paths
    try:
        AckStore(engine).acknowledge(NOTICE_VERSION)
    finally:
        engine.dispose()
    with TestClient(create_app(UISettings(), app_settings=settings), base_url=BASE) as c:
        yield c


def test_every_state_changing_route_is_mapped() -> None:
    """AC-32: a POST route that is not in the table (or a stale row) fails the build."""
    mapped = {case.route for case in [*CASES, VALIDATE_ONLY]}
    assert _routes("POST") == mapped


def test_every_read_route_is_mapped() -> None:
    assert _routes("GET") == set(READ_ROUTES)


@pytest.mark.parametrize(
    "words", [*READ_ROUTES.values(), *sorted({c.cli for c in CASES})], ids=" ".join
)
def test_each_mapped_cli_command_exists(words: tuple[str, ...]) -> None:
    """AC-32: the command a route maps to is a real, documented (`--help`) command."""
    assert _cli_resolves(words)
    result = runner.invoke(cli_app, [*[w for w in words if not w.startswith("{")], "--help"])
    assert result.exit_code == 0
    assert "Usage" in result.output


def _spy(monkeypatch: pytest.MonkeyPatch, *targets: str) -> list[str]:
    calls: list[str] = []
    for target in targets:
        module, name = _resolve(target)

        def reached(*_a: Any, _t: str = target, **_k: Any) -> Any:
            calls.append(_t)
            raise ReachedError

        monkeypatch.setattr(module, name, reached)
    return calls


@pytest.mark.parametrize("case", [*CASES, VALIDATE_ONLY], ids=lambda c: c.id)
def test_ui_route_and_cli_command_call_the_same_service(
    case: Case, client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AC-32: both entry points reach the one service function (verified by a spy)."""
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(PDF)
    token = csrf_token(client, "/cv")
    cli_target = case.cli_target or case.target
    calls = _spy(monkeypatch, case.target, *([cli_target] if cli_target != case.target else []))
    for stub in case.cli_stubs:
        module, name = _resolve(stub)
        monkeypatch.setattr(module, name, lambda *_a, **_k: "")

    files = {"file": ("cv.pdf", PDF, "application/pdf")} if case.upload else None
    with pytest.raises(ReachedError):
        client.post(case.path, data={"csrf_token": token, **case.form}, files=files)
    assert calls == [case.target]

    calls.clear()
    args = [str(pdf) if word == "{pdf}" else word for word in case.cli]
    result = runner.invoke(cli_app, args)
    assert isinstance(result.exception, ReachedError), result.output
    assert calls == [cli_target]
