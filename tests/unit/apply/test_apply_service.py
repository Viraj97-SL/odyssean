"""FR-14, FR-16, FR-1, FR-26 (A55): the pieces `odyssean.services.apply` supplies.

No browser and no network: the stores are throwaway SQLite files and the environment is built by
hand. Covers the posting reader, the schema-loader fallback for ATSs without a public schema API,
the allowlist refusal, and the drafter that turns every refusal into "do not draft".
"""

from pathlib import Path

import pytest
from sqlalchemy import select, update

from odyssean.apply.adapters.greenhouse import GreenhouseAdapter
from odyssean.apply.adapters.lever import LeverAdapter
from odyssean.apply.adapters.registry import default_registry
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.settings import ApplySettings
from odyssean.apply.store.migrate import open_apply_store
from odyssean.apply.store.tables import applications
from odyssean.config.settings import Settings
from odyssean.llm.protocol import LLMDisabledError, LLMResponse
from odyssean.privacy.consent import ConsentRefusedError
from odyssean.services import apply as service
from odyssean.services.apply_env import (
    ApplyEnvironment,
    greenhouse_schema_loader,
    posting_from_html,
)
from odyssean.storage.engine import create_db_engine
from odyssean.storage.tables import job as job_table
from snapshot_helpers import seed_jobs

LEVER_URL = "https://jobs.lever.co/acme/0c1b2a3d-0000-4000-8000-000000000001/apply"
GREENHOUSE_URL = "https://job-boards.greenhouse.io/acme/jobs/4242"


def _environment(*hosts: str) -> ApplyEnvironment:
    async def _unused(url: str) -> object:
        raise AssertionError("the posting must not be fetched before the form is known")

    def _refuse_browser(spec: object) -> object:
        raise AssertionError("planning must never open a browser")

    return ApplyEnvironment(
        registry=default_registry(),
        allowlist=Allowlist(hosts),
        opener=_refuse_browser,  # type: ignore[arg-type]
        schema_loader=greenhouse_schema_loader,
        fetch_posting=_unused,  # type: ignore[arg-type]
        wait_for_user=lambda session: None,
    )


def _context(tmp_path: Path, apply_url: str, *hosts: str) -> service.ApplyContext:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    jobs = create_db_engine(settings)
    seed_jobs(jobs, [{"job_id": "j1", "company_name": "Acme Ltd"}])
    with jobs.begin() as conn:
        conn.execute(
            update(job_table).where(job_table.c.job_id == "j1").values(apply_url=apply_url)
        )
    jobs.dispose()
    return service.ApplyContext(
        settings,
        ApplySettings(),
        open_apply_store(settings),
        lambda s, a: _environment(*hosts),
    )


def _applications(ctx: service.ApplyContext) -> list[str]:
    with ctx.engine.connect() as conn:
        return list(conn.execute(select(applications.c.application_id)).scalars())


def test_posting_text_is_extracted_without_scripts() -> None:
    """FR-21: the re-fetched posting becomes a title and visible text; scripts are dropped."""
    page = posting_from_html(
        "<html><head><title> ML  Engineer </title><style>p{}</style></head>"
        "<body><script>var secret=1</script><h1>Join us</h1><p>We are hiring.</p></body></html>"
    )
    assert page.title == "ML Engineer"
    assert page.text == "Join us We are hiring."


def test_only_greenhouse_has_a_schema_loader() -> None:
    """FR-10: Lever and Ashby have no public schema API; Greenhouse needs a recognised URL."""
    assert greenhouse_schema_loader(GreenhouseAdapter(), GREENHOUSE_URL) is not None
    assert (
        greenhouse_schema_loader(GreenhouseAdapter(), "https://job-boards.greenhouse.io/") is None
    )
    assert greenhouse_schema_loader(LeverAdapter(), LEVER_URL) is None


async def test_lever_job_stops_with_the_manual_link_and_plans_nothing(tmp_path: Path) -> None:
    """FR-14: no form schema means "apply manually" with the link, and no application is created."""
    ctx = _context(tmp_path, LEVER_URL, "jobs.lever.co")
    with pytest.raises(service.ApplyServiceError, match="no public form schema") as caught:
        await service.plan_job(ctx, "j1")
    assert LEVER_URL in str(caught.value)
    assert _applications(ctx) == []


async def test_job_outside_the_allowlist_is_a_policy_refusal(tmp_path: Path) -> None:
    """FR-1: a host that is not allowlisted is refused with exit code 3 and the link kept."""
    ctx = _context(tmp_path, "https://careers.example.test/apply/1", "job-boards.greenhouse.io")
    with pytest.raises(service.ManualApplyError) as caught:
        await service.plan_job(ctx, "j1")
    assert caught.value.exit_code == 3
    assert "careers.example.test" in str(caught.value)


async def test_unknown_job_is_a_hard_failure(tmp_path: Path) -> None:
    ctx = _context(tmp_path, GREENHOUSE_URL, "job-boards.greenhouse.io")
    with pytest.raises(Exception, match="no such job"):
        await service.plan_job(ctx, "missing")


class _RefusingClient:
    enabled = True

    def __init__(self, error: Exception) -> None:
        self._error = error
        self.calls = 0

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.calls += 1
        raise self._error


async def test_drafting_turns_a_consent_refusal_into_needs_user_and_stays_off() -> None:
    """FR-16, FR-19: no consent means no draft and no second attempt; the reason is kept."""
    inner = _RefusingClient(ConsentRefusedError("gemini", "non_interactive"))
    drafter = service._DraftingLLM(inner)
    assert drafter.enabled
    with pytest.raises(LLMDisabledError):
        await drafter.complete("prompt")
    assert drafter.enabled is False
    assert drafter.reason is not None
    assert "no consent" in drafter.reason
    with pytest.raises(LLMDisabledError):
        await drafter.complete("again")
    assert inner.calls == 1


def test_no_provider_means_drafting_is_off() -> None:
    drafter = service._DraftingLLM(None)
    assert drafter.enabled is False
    assert drafter.reason == "no LLM provider is configured"
