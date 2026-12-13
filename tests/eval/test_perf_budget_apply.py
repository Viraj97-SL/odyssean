"""NFR-1, NFR-5 (A69): assisted-apply performance budgets. Marker `perf`; report-only in CI.

Excluded from the default run (`-m "not perf"`); run with `uv run pytest -m perf --no-cov
tests/eval/test_perf_budget_apply.py -s`. Budgets are the provisional SPEC-003 figures: plan one
form (schema, mapping, no LLM) in under 10 s excluding network, fill 20 fields in under 15 s, and
at most 10 LLM questions per form. Localhost mock ATS only; no real site.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from apply_harness import ats_page, ats_server  # noqa: F401 - fixtures `page` and `server`
from sqlalchemy import Engine

from mock_ats import MockAtsServer
from odyssean.apply.adapters.greenhouse import GreenhouseAdapter
from odyssean.apply.allowlist import Allowlist
from odyssean.apply.audit import AuditLog
from odyssean.apply.fill.botwall import BotWallMonitor
from odyssean.apply.fill.engine import FillEngine, FillItem
from odyssean.apply.guard import ActionGuard
from odyssean.apply.models import FormField, FormSchema
from odyssean.apply.plan import PlanRequest, plan_application
from odyssean.apply.preconditions import PostingPage
from odyssean.apply.schema.dom_snapshot import register_snapshot_script, take_snapshot
from odyssean.apply.settings import ApplySettings
from odyssean.apply.store.migrate import open_apply_store
from odyssean.config.settings import Settings
from odyssean.llm.protocol import LLMResponse
from odyssean.metrics.apply_profile import synthetic_candidate_profile
from odyssean.metrics.apply_truth import load_truth
from odyssean.profile.models import RedactedRole, ScoringView

pytestmark = pytest.mark.perf

FORMS = Path(__file__).resolve().parents[1] / "fixtures" / "apply"
PLAN_BUDGET_S = 10.0
FILL_BUDGET_S = 15.0
FILL_FIELDS = 20
MAX_LLM_QUESTIONS = 10
TEXT_CONTROLS = {"text", "email", "tel", "url", "textarea"}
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
    enabled = True

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.calls += 1
        return LLMResponse(text=ANSWER, input_tokens=10, output_tokens=10)


async def _posting(url: str) -> PostingPage:
    return PostingPage("ML Engineer", "We are hiring.")


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    return open_apply_store(Settings(_env_file=None, data_dir=tmp_path / "data"))


def _request(engine: Engine, schema: FormSchema, llm: _Stub) -> PlanRequest:
    async def load() -> FormSchema:
        return schema

    view = ScoringView(
        roles=[RedactedRole(start="2021-03", employer="Northwind", title="ML Engineer")]
    )
    return PlanRequest(
        job_id="job-1",
        employer="Acme",
        apply_url="https://job-boards.greenhouse.io/acme/jobs/1",
        adapter=GreenhouseAdapter(),
        profile=synthetic_candidate_profile(),
        view=view,
        load_schema=load,
        fetch_posting=_posting,
        engine=engine,
        audit=AuditLog(engine),
        settings=ApplySettings(),
        llm=llm,
        new_id=lambda: "app-perf",
    )


def _schema_of(form_id: str, pack: str = "greenhouse") -> FormSchema:
    truth = load_truth(FORMS / pack / f"{form_id}.truth.json")
    kinds = {"number": "text", "checkbox_group": "checkbox", "hidden": "other", "custom": "other"}
    fields = [
        FormField(
            field_id=f.name,
            label=f.label,
            kind=kinds.get(f.control, f.control),  # type: ignore[arg-type]
            required=f.required,
            options=f.options,
        )
        for f in truth.fields
    ]
    return FormSchema(ats="greenhouse", fields=fields)


async def test_planning_one_form_without_llm_is_under_budget(
    engine: Engine, record_property: Callable[[str, object], None]
) -> None:
    """NFR-1: schema, mapping and plan for the largest form, no LLM, in under 10 s."""
    llm = _Stub()
    llm.enabled = False
    started = time.perf_counter()
    result = await plan_application(_request(engine, _schema_of("gh07"), llm))
    elapsed = time.perf_counter() - started
    record_property("plan_gh07_seconds", round(elapsed, 3))
    assert result.plan is not None
    assert llm.calls == 0
    assert elapsed < PLAN_BUDGET_S


async def test_at_most_ten_llm_questions_per_form(
    engine: Engine, record_property: Callable[[str, object], None]
) -> None:
    """NFR-1, NFR-5: 15 free-text questions make at most 10 model calls."""
    questions = [
        FormField(field_id=f"q{i}", label=f"Tell us about topic {i}", kind="textarea")
        for i in range(15)
    ]
    llm = _Stub()
    result = await plan_application(
        _request(engine, FormSchema(ats="greenhouse", fields=questions), llm)
    )
    record_property("llm_calls_for_15_questions", llm.calls)
    assert result.plan is not None
    assert 0 < llm.calls <= MAX_LLM_QUESTIONS


def _fill_form(
    page: Any, server: MockAtsServer, guard: ActionGuard, form: tuple[str, str], count: int
) -> tuple[int, float]:
    """Fill the first `count` text fields of one mock form; return (filled, seconds of filling)."""
    pack, form_id = form
    truth = load_truth(FORMS / pack / f"{form_id}.truth.json")
    names = [f.name for f in truth.fields if f.control in TEXT_CONTROLS][:count]
    page.goto(server.url_for(pack, form_id))
    snapshot = take_snapshot(page, guard)
    items = [FillItem(name, name, f"value {i}") for i, name in enumerate(names)]
    started = time.perf_counter()
    outcomes = FillEngine(page, guard, BotWallMonitor([])).fill_text(items, snapshot)
    return sum(o.status == "filled" for o in outcomes), time.perf_counter() - started


@pytest.mark.browser
@pytest.mark.enable_socket
def test_filling_twenty_fields_is_under_budget(
    page: Any, server: MockAtsServer, record_property: Callable[[str, object], None]
) -> None:
    """NFR-1: deterministic filling of 20 text fields through the real input path, under 15 s.

    No single mock form has 20 text fields, so 15 are filled on gh07 and 5 on lv06.
    """
    guard = ActionGuard(Allowlist([], localhost_harness=True))
    register_snapshot_script(guard)
    first, first_s = _fill_form(page, server, guard, ("greenhouse", "gh07"), 15)
    second, second_s = _fill_form(page, server, guard, ("lever", "lv06"), FILL_FIELDS - 15)
    elapsed = first_s + second_s
    record_property("fill_seconds", round(elapsed, 3))
    record_property("fields_filled", first + second)
    assert first + second == FILL_FIELDS
    assert elapsed < FILL_BUDGET_S
    assert server.posts() == []
