"""SPEC-006 FR-10, FR-19 (AC-7): the supervisor-run pages, over the same service as the CLI.

Runs are started through the real service on a throwaway apply store. Tier 1 runs over an injected
environment whose browser and posting fetch raise if touched: no network, no browser, no ATS.
"""

import os
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from odyssean.apply.ack import NOTICE_VERSION, AckStore
from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings, UISettings
from odyssean.orchestrator.models import Tier
from odyssean.orchestrator.supervisor import DEFAULT_MAX_JOBS
from odyssean.services import apply_env, apply_run
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job as job_table
from odyssean.ui.app import create_app
from odyssean.ui.routes import runs as runs_routes
from snapshot_helpers import seed_jobs
from ui_helpers import csrf_token

BASE = "http://127.0.0.1:8765"
JOB_ID = "job-lv01"
LEVER_URL = "https://jobs.lever.co/acme/0c1b2a3d-0000-4000-8000-000000000001/apply"
HOSTILE = "<script>alert(1)</script>"


def _environment(settings: Settings, apply_settings: Any) -> apply_env.ApplyEnvironment:
    async def _unused(url: str) -> object:
        raise AssertionError("the posting must not be fetched")

    def _refuse_browser(spec: object) -> object:
        raise AssertionError("tier 1 must never open a browser")

    return apply_env.ApplyEnvironment(
        registry=default_registry(),
        allowlist=Allowlist(("jobs.lever.co",)),
        opener=_refuse_browser,  # type: ignore[arg-type]
        schema_loader=apply_env.greenhouse_schema_loader,
        fetch_posting=_unused,  # type: ignore[arg-type]
        wait_for_user=lambda session, tick: None,
    )


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    for key in [k for k in os.environ if k.startswith("ODYSSEAN_")]:
        monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runs_routes, "_reader_environment", _environment)
    made = Settings(_env_file=None, data_dir=tmp_path / "data", features={"assisted_apply": True})
    jobs = create_db_engine(made)
    seed_jobs(jobs, [{"job_id": JOB_ID, "company_name": "Northwind Ltd"}])
    with jobs.begin() as conn:
        conn.execute(
            update(job_table).where(job_table.c.job_id == JOB_ID).values(apply_url=LEVER_URL)
        )
    jobs.dispose()
    return made


def _acknowledge(settings: Settings) -> None:
    engine = open_apply_store(settings)
    try:
        AckStore(engine).acknowledge(NOTICE_VERSION)
    finally:
        engine.dispose()


@pytest.fixture
def client(settings: Settings) -> TestClient:
    _acknowledge(settings)
    return TestClient(create_app(UISettings(), app_settings=settings), base_url=BASE)


def _start(client: TestClient, job_ids: str, max_tier: str = "1") -> Any:
    token = csrf_token(client, "/apply/runs")
    return client.post(
        "/apply/runs",
        data={"csrf_token": token, "job_ids": job_ids, "max_tier": max_tier},
        follow_redirects=False,
    )


def _run_path(response: Any) -> str:
    assert response.status_code == 303, response.text
    location: str = response.headers["location"]
    assert re.fullmatch(r"/apply/runs/[0-9a-f]{32}", location), location
    return location


def test_runs_page_is_empty_then_lists_a_started_run(client: TestClient) -> None:
    """FR-10: the list page starts empty, offers the start form, and then links each run."""
    empty = client.get("/apply/runs")
    assert empty.status_code == 200
    assert "No runs yet" in empty.text
    assert 'action="/apply/runs"' in empty.text

    path = _run_path(_start(client, JOB_ID))

    listed = client.get("/apply/runs")
    assert f'href="{path}"' in listed.text
    assert "finished" in listed.text
    assert "No runs yet" not in listed.text


def test_run_page_shows_tasks_and_the_whiteboard_timeline(client: TestClient) -> None:
    """FR-10, FR-19: per job the status, tier, attempts and user action; then every entry."""
    path = _run_path(_start(client, f"{JOB_ID}, nope"))

    page = client.get(path)

    assert page.status_code == 200
    for expected in (JOB_ID, "needs you", LEVER_URL, "nope", "stopped"):
        assert expected in page.text
    kinds = re.findall(r'<td class="kind">([a-z]+)</td>', page.text)
    assert kinds[0] == "plan"
    assert kinds[1:4] == ["delegation", "event", "decision"]
    assert kinds[-1] == "report"
    assert "no_form_schema" in page.text


def test_post_calls_the_cli_service_with_the_parsed_form(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-10: job ids split on spaces, commas and new lines; `max_tier` reaches the service."""
    calls: list[tuple[list[str], Tier]] = []
    original = apply_run.run_jobs

    async def spy(ctx: Any, job_ids: Any, *, max_tier: Tier) -> Any:
        calls.append((list(job_ids), max_tier))
        return await original(ctx, job_ids, max_tier=max_tier)

    monkeypatch.setattr(apply_run, "run_jobs", spy)

    _run_path(_start(client, f" {JOB_ID},nope\r\n other ", max_tier="2"))

    assert calls == [([JOB_ID, "nope", "other"], Tier.LLM)]


def test_jobs_past_the_budget_show_as_not_attempted(client: TestClient) -> None:
    """FR-10 (AC-7): the run page lists the job the budget did not cover, and why."""
    job_ids = " ".join(f"job-{n}" for n in range(DEFAULT_MAX_JOBS + 1))

    page = client.get(_run_path(_start(client, job_ids))).text

    assert "not attempted" in page
    assert "budget" in page


def test_untrusted_text_is_escaped_on_the_run_pages(client: TestClient) -> None:
    """FR-10 (NFR security): a hostile job id comes back escaped in the tasks and the timeline."""
    path = _run_path(_start(client, HOSTILE))

    page = client.get(path).text

    assert HOSTILE not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert HOSTILE not in client.get("/apply/runs").text


def test_bad_requests_are_refused_and_store_nothing(client: TestClient) -> None:
    """FR-10: an empty list, an over-long id or a tier outside 1 to 3 starts no run."""
    assert _start(client, " , ").status_code == 409
    assert _start(client, "x" * 65).status_code == 409
    assert _start(client, JOB_ID, max_tier="4").status_code == 422
    assert _start(client, JOB_ID, max_tier="0").status_code == 422
    assert "No runs yet" in client.get("/apply/runs").text


def test_a_forged_post_starts_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-10: POST /apply/runs needs the CSRF token and the same origin, like every other POST."""
    calls: list[object] = []

    async def spy(*args: object, **kwargs: object) -> Any:
        calls.append(args)
        raise AssertionError("a forged request reached the service")

    monkeypatch.setattr(apply_run, "run_jobs", spy)
    token = csrf_token(client, "/apply/runs")

    missing = client.post("/apply/runs", data={"job_ids": JOB_ID})
    wrong = client.post("/apply/runs", data={"job_ids": JOB_ID, "csrf_token": "x.y"})
    cross = client.post(
        "/apply/runs",
        data={"job_ids": JOB_ID, "csrf_token": token},
        headers={"Origin": "http://evil.example"},
    )

    assert [missing.status_code, wrong.status_code, cross.status_code] == [403, 403, 403]
    assert calls == []


def test_unknown_run_is_a_404_page(client: TestClient) -> None:
    """FR-10: an unknown run id gets the refusal page, with the id escaped."""
    page = client.get("/apply/runs/" + "0" * 32)
    assert page.status_code == 404
    assert "no such run" in page.text


def test_runs_pages_pass_the_feature_flag_and_the_notice(settings: Settings) -> None:
    """FR-10: the same gate as every apply page: flag off is refused, no notice redirects."""
    unacknowledged = TestClient(create_app(UISettings(), app_settings=settings), base_url=BASE)
    for path in ("/apply/runs", "/apply/runs/abc"):
        response = unacknowledged.get(path, follow_redirects=False)
        assert response.status_code == 303, path
        assert response.headers["location"] == "/apply/notice"

    off = Settings(_env_file=None, data_dir=settings.data_dir)  # the flag is off by default
    disabled = TestClient(create_app(UISettings(), app_settings=off), base_url=BASE)
    for path in ("/apply/runs", "/apply/runs/abc"):
        assert disabled.get(path).status_code == 403, path


def test_applications_page_links_to_runs_and_no_page_offers_to_submit(client: TestClient) -> None:
    """FR-10; SPEC-006 3.1: "Runs" is linked from Applications; a run page never submits."""
    assert 'href="/apply/runs"' in client.get("/apply/approvals").text
    path = _run_path(_start(client, JOB_ID))
    for url in ("/apply/runs", path):
        html = client.get(url).text.lower()
        actions = re.findall(r'action="([^"]*)"', html) + re.findall(r'href="([^"]*)"', html)
        assert not [a for a in actions if a.rstrip("/").endswith("/submit")], url
        assert "submit application" not in html, url
