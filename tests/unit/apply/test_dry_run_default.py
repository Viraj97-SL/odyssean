"""FR-2 (AC-2), FR-14, FR-19, FR-20: `apply plan` is a dry run; it never launches a browser."""

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, select

from odyssean.apply.adapters.greenhouse import GreenhouseAdapter
from odyssean.apply.audit import AuditLog
from odyssean.apply.flow.machine import State
from odyssean.apply.models import FormField, FormSchema
from odyssean.apply.plan import PlanRequest, plan_application
from odyssean.apply.plan_store import load_plan
from odyssean.apply.preconditions import PostingPage
from odyssean.apply.settings import ApplySettings
from odyssean.apply.store.migrate import open_apply_store
from odyssean.apply.store.tables import applications
from odyssean.config.settings import Settings
from odyssean.llm.protocol import LLMResponse
from odyssean.profile.models import (
    CandidateProfile,
    Identity,
    RedactedRole,
    ScoringView,
    UserFacts,
)

URL = "https://job-boards.greenhouse.io/acme/jobs/1"
ANSWER = json.dumps(
    {
        "value": "I worked as an ML Engineer at Northwind.",
        "citations": [{"kind": "profile_field", "field_id": "role:0"}],
        "confidence": 0.8,
        "abstain": False,
        "reason": None,
    }
)


class _Stub:
    name = "stub"

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled
        self.calls = 0

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.calls += 1
        return LLMResponse(text=ANSWER, input_tokens=10, output_tokens=10)


async def _open(url: str) -> PostingPage:
    return PostingPage("ML Engineer", "We are hiring.")


def _field(field_id: str, label: str, kind: Any = "text", **kw: Any) -> FormField:
    return FormField(field_id=field_id, label=label, kind=kind, **kw)


def _schema(*extra: FormField) -> FormSchema:
    base = [
        _field("first_name", "First name", required=True),
        _field("email", "Email", "email", required=True),
        _field("notice", "Notice period"),
        _field("gender", "Gender", "select", options=["Female", "Male", "Prefer not to say"]),
        _field("website_url", "Leave blank", flags=["honeypot"]),
        _field("why_us", "Why do you want to join us?", "textarea"),
    ]
    return FormSchema(ats="greenhouse", fields=[*base, *extra])


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    return open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))


def _request(
    engine: Engine,
    schema: FormSchema,
    *,
    llm: _Stub | None = None,
    settings: ApplySettings | None = None,
    facts: UserFacts | None = None,
    fetch: Any = _open,
) -> PlanRequest:
    async def load() -> FormSchema:
        return schema

    profile = CandidateProfile(
        profile_id="p1",
        parse_method="rules",
        source_file_hash="a" * 64,
        identity=Identity(name="Alex Example", email="alex@example.test"),
        user_facts=facts or UserFacts(),
    )
    view = ScoringView(
        roles=[RedactedRole(start="2021-03", employer="Northwind", title="ML Engineer")]
    )
    return PlanRequest(
        job_id="job-1",
        employer="Acme",
        apply_url=URL,
        adapter=GreenhouseAdapter(),
        profile=profile,
        view=view,
        load_schema=load,
        fetch_posting=fetch,
        engine=engine,
        audit=AuditLog(engine),
        settings=settings or ApplySettings(),
        llm=llm or _Stub(),
        new_id=lambda: "app-1",
    )


def _spy_browser(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    launched: list[str] = []

    def spy(name: str) -> Any:
        def _launch(*args: object, **kwargs: object) -> None:
            launched.append(name)
            raise AssertionError(f"{name} must not run during a dry run")

        return _launch

    import playwright.async_api
    import playwright.sync_api

    import odyssean.apply.launch as launch

    monkeypatch.setattr(playwright.sync_api, "sync_playwright", spy("sync_playwright"))
    monkeypatch.setattr(playwright.async_api, "async_playwright", spy("async_playwright"))
    monkeypatch.setattr(launch, "build_launch_spec", spy("build_launch_spec"))
    return launched


async def test_plan_launches_no_browser(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """AC-2: a plan prints a review pack, launches no browser and types nothing."""
    launched = _spy_browser(monkeypatch)
    result = await plan_application(_request(engine, _schema()))
    assert launched == []
    assert result.plan is not None
    assert result.blockers == ()
    assert result.plan.state == State.AWAITING_APPROVAL.value
    assert result.plan.approved_set_hash is None
    assert "Review pack:" in result.review_text
    assert json.loads(result.review_json)["fields"]
    with engine.connect() as conn:
        state = conn.execute(select(applications.c.state)).scalar_one()
    assert state == State.AWAITING_APPROVAL.value


async def test_field_statuses_follow_the_pipeline(engine: Engine) -> None:
    """FR-11, FR-18, FR-20: profile ready, sensitive blank, honeypot refused, LLM verified."""
    result = await plan_application(_request(engine, _schema()))
    assert result.plan is not None
    by_id = {f.field_id: f for f in result.plan.fields}
    assert (by_id["first_name"].status, by_id["first_name"].value) == ("ready", "Alex")
    assert by_id["first_name"].origin == "profile"
    assert by_id["email"].value == "alex@example.test"
    assert by_id["notice"].status == "needs_user"
    assert by_id["gender"].status == "needs_user"
    assert by_id["website_url"].status == "refused"
    assert by_id["why_us"].status == "ready"
    assert by_id["why_us"].origin == "llm_answer"
    assert [f.field_id for f in result.plan.fields] == [f.field_id for f in _schema().fields]


async def test_sensitive_fields_use_only_user_facts_and_never_the_llm(engine: Engine) -> None:
    """FR-18: a notice-period fact fills the field; no model call is made for it."""
    llm = _Stub()
    request = _request(engine, _schema(), llm=llm, facts=UserFacts(notice_period="1 month"))
    result = await plan_application(request)
    assert result.plan is not None
    notice = next(f for f in result.plan.fields if f.field_id == "notice")
    assert (notice.status, notice.value, notice.origin) == ("ready", "1 month", "user_fact")
    assert llm.calls == 1  # only the one free-text question


async def test_llm_disabled_leaves_free_text_to_the_user(engine: Engine) -> None:
    """FR-16: with the model off (the default) no call is made and the question is `needs_user`."""
    llm = _Stub(enabled=False)
    result = await plan_application(_request(engine, _schema(), llm=llm))
    assert result.plan is not None
    why = next(f for f in result.plan.fields if f.field_id == "why_us")
    assert (why.status, why.reason) == ("needs_user", "llm_disabled")
    assert llm.calls == 0


async def test_per_form_cap_applies_to_the_plan(engine: Engine) -> None:
    """FR-19: with a cap of one call, the second free-text question ends `cost_cap`."""
    schema = _schema(_field("q2", "Describe a project you are proud of", "textarea"))
    settings = ApplySettings.model_validate({"llm": {"max_calls_per_form": 1}})
    llm = _Stub()
    result = await plan_application(_request(engine, schema, llm=llm, settings=settings))
    assert result.plan is not None
    by_id = {f.field_id: f for f in result.plan.fields}
    assert llm.calls == 1
    assert by_id["why_us"].status == "ready"
    assert (by_id["q2"].status, by_id["q2"].reason) == ("needs_user", "cost_cap")


async def test_api_only_field_is_never_planned_for_filling(engine: Engine) -> None:
    """A29 follow-up: a field the API lists but the page lacks is not filled."""
    schema = _schema(_field("resume_text", "Resume text", "textarea", source="api"))
    result = await plan_application(_request(engine, schema))
    assert result.plan is not None
    field = next(f for f in result.plan.fields if f.field_id == "resume_text")
    assert field.status == "unmapped"
    assert field.value is None


async def test_blocked_plan_creates_nothing_and_calls_no_model(engine: Engine) -> None:
    """FR-21: a closed posting blocks the plan: no application row and no LLM call."""

    async def closed(url: str) -> PostingPage:
        return PostingPage("x", "This position has been filled.")

    llm = _Stub()
    result = await plan_application(_request(engine, _schema(), llm=llm, fetch=closed))
    assert result.plan is None
    assert [b.code for b in result.blockers] == ["posting_closed"]
    assert llm.calls == 0
    with engine.connect() as conn:
        assert conn.execute(select(applications.c.application_id)).all() == []


async def test_mostly_unmapped_required_fields_make_the_form_unsupported(engine: Engine) -> None:
    """FR-14: required fields we cannot map above the threshold stop the plan."""
    odd = [
        _field(f"x{i}", f"Strange control {i}", "select", required=True, options=["a"])
        for i in range(4)
    ]
    schema = FormSchema(
        ats="greenhouse", fields=[_field("email", "Email", "email", required=True), *odd]
    )
    result = await plan_application(_request(engine, schema))
    assert result.plan is None
    assert [b.code for b in result.blockers] == ["unsupported_form"]


async def test_plan_is_persisted_for_approval(engine: Engine) -> None:
    """A52: the plan built by `apply plan` is stored, so approve and open can load it."""
    result = await plan_application(_request(engine, _schema()))
    assert result.plan is not None
    assert load_plan(engine, "app-1") == result.plan
