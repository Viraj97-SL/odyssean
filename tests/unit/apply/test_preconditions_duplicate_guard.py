"""FR-21 (AC-21), T-48: preconditions block a plan; the duplicate guard needs a logged override."""

from pathlib import Path

import pytest
from sqlalchemy import Engine

from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.handwritten import HandWrittenFlow
from odyssean.apply.flow.machine import State
from odyssean.apply.flow.protocol import NewApplication
from odyssean.apply.models import FormField, FormSchema
from odyssean.apply.preconditions import (
    PostingPage,
    PreconditionInputs,
    check_preconditions,
)
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings
from odyssean.profile.models import CandidateProfile, Identity, ParseReport

HASH = "a" * 64
OPEN_PAGE = PostingPage("ML Engineer", "Apply now. We are hiring a machine learning engineer.")
CLOSED_PAGE = PostingPage("ML Engineer", "Sorry, this position has been filled.")


class _Fetcher:
    def __init__(self, page: PostingPage | Exception = OPEN_PAGE) -> None:
        self.page = page
        self.urls: list[str] = []

    async def __call__(self, url: str) -> PostingPage:
        self.urls.append(url)
        if isinstance(self.page, Exception):
            raise self.page
        return self.page


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    return open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))


def _schema(*extra: FormField) -> FormSchema:
    fields = [
        FormField(field_id="first_name", label="First name", kind="text", required=True),
        FormField(field_id="email", label="Email", kind="email", required=True),
        FormField(field_id="phone", label="Phone", kind="tel", required=True),
        *extra,
    ]
    return FormSchema(ats="greenhouse", fields=fields)


def _profile(*, phone: str | None = "+44 7700 900000", dropped: int = 0) -> CandidateProfile:
    return CandidateProfile(
        profile_id="p1",
        parse_method="rules",
        source_file_hash=HASH,
        identity=Identity(name="Alex Example", email="alex@example.test", phone=phone),
        parse_report=ParseReport(unverified_dropped=dropped),
    )


def _inputs(
    engine: Engine,
    *,
    schema: FormSchema | None = None,
    profile: CandidateProfile | None = None,
    fetcher: _Fetcher | None = None,
    cluster: tuple[str, ...] = ("job-1",),
    override: bool = False,
) -> PreconditionInputs:
    return PreconditionInputs(
        job_id="job-1",
        apply_url="https://job-boards.greenhouse.io/acme/jobs/1",
        schema=schema or _schema(),
        profile=profile or _profile(),
        fetch_posting=fetcher or _Fetcher(),
        cluster_job_ids=cluster,
        engine=engine,
        audit=AuditLog(engine),
        override_duplicate=override,
    )


def _existing(engine: Engine, app_id: str, job_id: str, final: State | None) -> None:
    flow = HandWrittenFlow(engine, AuditLog(engine))
    flow.start(NewApplication(app_id, job_id, "Acme", "greenhouse", "greenhouse"))
    flow.request_approval(app_id)
    if final is State.CONFIRMED:
        flow.approve(app_id, HASH)
        flow.open_browser(app_id)
        flow.begin_fill(app_id)
        flow.finish_fill(app_id)
        flow.conclude(app_id, State.CONFIRMED, "confirmation page")


async def test_all_clear_passes(engine: Engine) -> None:
    """FR-21: a complete profile, an open posting and no earlier application pass."""
    fetcher = _Fetcher()
    result = await check_preconditions(_inputs(engine, fetcher=fetcher))
    assert result.ok
    assert result.blockers == ()
    assert fetcher.urls == ["https://job-boards.greenhouse.io/acme/jobs/1"]


async def test_missing_required_identity_field_blocks(engine: Engine) -> None:
    """AC-21: a profile without the phone number the form requires is blocked, naming it."""
    result = await check_preconditions(_inputs(engine, profile=_profile(phone=None)))
    assert [b.code for b in result.blockers] == ["missing_identity"]
    assert "phone" in result.blockers[0].message


async def test_closed_posting_blocks(engine: Engine) -> None:
    """AC-21: a posting that is now closed is blocked."""
    result = await check_preconditions(_inputs(engine, fetcher=_Fetcher(CLOSED_PAGE)))
    assert [b.code for b in result.blockers] == ["posting_closed"]


async def test_unreachable_posting_blocks(engine: Engine) -> None:
    """FR-21: if openness cannot be confirmed the plan is blocked, not assumed open."""
    result = await check_preconditions(_inputs(engine, fetcher=_Fetcher(OSError("down"))))
    assert [b.code for b in result.blockers] == ["posting_unreachable"]


async def test_unverified_dropped_on_used_field_blocks(engine: Engine) -> None:
    """AC-21: dropped unverified fields block when the form asks for what they feed."""
    employer = FormField(field_id="current_employer", label="Current company", kind="text")
    blocked = await check_preconditions(
        _inputs(engine, schema=_schema(employer), profile=_profile(dropped=2))
    )
    assert [b.code for b in blocked.blockers] == ["unverified_dropped"]
    unused = await check_preconditions(_inputs(engine, profile=_profile(dropped=2)))
    assert unused.ok


async def test_confirmed_application_in_cluster_blocks(engine: Engine) -> None:
    """AC-21: a confirmed application for another posting in the dedup cluster blocks."""
    _existing(engine, "app-old", "job-0", State.CONFIRMED)
    result = await check_preconditions(_inputs(engine, cluster=("job-1", "job-0")))
    assert [b.code for b in result.blockers] == ["duplicate_application"]
    assert "app-old" in result.blockers[0].message
    elsewhere = await check_preconditions(_inputs(engine, cluster=("job-1",)))
    assert elsewhere.ok


async def test_duplicate_override_is_logged(engine: Engine) -> None:
    """AC-21: overriding the duplicate guard passes, and the override is in the audit log."""
    _existing(engine, "app-old", "job-1", State.CONFIRMED)
    audit = AuditLog(engine)
    result = await check_preconditions(_inputs(engine, override=True))
    assert result.ok
    flags = [r for r in audit.records() if r.event_type == "flag"]
    assert flags[-1].payload["meta"]["flag"] == "duplicate_override"
    assert flags[-1].payload["meta"]["matches"] == ["app-old"]
    assert audit.verify().ok


async def test_planned_application_does_not_block_replanning(engine: Engine) -> None:
    """FR-21: only confirmed, attested or in-flight applications count as duplicates."""
    _existing(engine, "app-draft", "job-1", None)
    assert (await check_preconditions(_inputs(engine))).ok
