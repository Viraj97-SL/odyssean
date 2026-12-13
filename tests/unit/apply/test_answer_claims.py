"""FR-17, FR-30 (T-42), A48: the optional ClaimVerifier only ever tightens the rule floor."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError
from sqlalchemy import Engine

from odyssean.apply.answers.claims import ClaimJudge, ClaimVerifier, LLMClaimJudge
from odyssean.apply.answers.context import AnswerContext, ContextSnippet
from odyssean.apply.answers.verify import verify_answer
from odyssean.apply.models import FieldPlan, ProfileFieldCitation, ProposedAnswer
from odyssean.config.settings import PrivacySettings, Settings
from odyssean.llm.accounting import LLMBudget
from odyssean.llm.protocol import LLMDisabledError, LLMResponse
from odyssean.privacy.consent import ConsentGuard, ConsentRefusedError, ConsentStore
from odyssean.privacy.gate import GateBlockedError, RedactionGate
from odyssean.privacy.llm import GateContext, GatedLLMClient, PromptCapture
from odyssean.privacy.redaction import Redactor
from odyssean.privacy.spans import PiiSpan
from odyssean.profile.models import Identity, UserFacts
from odyssean.storage.cv_store import ensure_cv_store, migrate_cv_store

CONTEXT = AnswerContext(
    (ContextSnippet("role:0", "ML Engineer at Northwind. Built a ranker in Python."),), ""
)
GOOD = ProposedAnswer(
    value="I built a ranker in Python at Northwind.",
    citations=[ProfileFieldCitation(field_id="role:0")],
    confidence=0.9,
    abstain=False,
)
UNSUPPORTED = ProposedAnswer(
    value="I built a ranker in Python at Northwind and led a team of Rust engineers.",
    citations=[ProfileFieldCitation(field_id="role:0")],
    confidence=0.9,
    abstain=False,
)


class _Judge:
    def __init__(self, flagged: list[str]) -> None:
        self.flagged = flagged
        self.calls = 0

    async def unsupported(self, answer: str, cited_text: str) -> list[str]:
        self.calls += 1
        return self.flagged


class _StubLLM:
    name = "stub"
    enabled = True

    def __init__(self, text: str) -> None:
        self.text = text
        self.prompts: list[str] = []

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.prompts.append(prompt)
        return LLMResponse(text=self.text)


def _ready() -> FieldPlan:
    plan = verify_answer("q", GOOD, CONTEXT)
    assert plan.status == "ready"
    return plan


async def test_off_by_default_never_calls_the_judge() -> None:
    judge = _Judge(["Rust"])
    plan = await ClaimVerifier(judge).tighten(_ready(), GOOD, CONTEXT)
    assert plan.status == "ready"
    assert judge.calls == 0


async def test_enabled_verifier_turns_a_flagged_ready_draft_into_needs_user() -> None:
    verifier = ClaimVerifier(_Judge(["led a team"]), enabled=True)
    plan = await verifier.tighten(_ready(), GOOD, CONTEXT)
    assert plan.status == "needs_user"
    assert plan.value is None
    assert plan.reason is not None
    assert "led a team" in plan.reason


async def test_enabled_verifier_passes_a_clean_draft_through_unchanged() -> None:
    ready = _ready()
    plan = await ClaimVerifier(_Judge([]), enabled=True).tighten(ready, GOOD, CONTEXT)
    assert plan == ready


async def test_optional_verifier_cannot_relax_rule_floor() -> None:
    """FR-17, T-42: a judge that approves everything cannot make a rejected draft ready."""
    floor = verify_answer("q", UNSUPPORTED, CONTEXT)
    assert floor.status == "needs_user"
    judge = _Judge([])
    plan = await ClaimVerifier(judge, enabled=True).tighten(floor, UNSUPPORTED, CONTEXT)
    assert plan == floor
    assert judge.calls == 0


@given(
    flagged=st.lists(st.text(max_size=20), max_size=3),
    enabled=st.booleans(),
    answer=st.sampled_from([GOOD, UNSUPPORTED]),
)
async def test_property_status_never_improves(
    flagged: list[str], enabled: bool, answer: ProposedAnswer
) -> None:
    """One-way property: output ready implies input ready and an identical plan."""
    before = verify_answer("q", answer, CONTEXT)
    after = await ClaimVerifier(_Judge(flagged), enabled=enabled).tighten(before, answer, CONTEXT)
    if after.status == "ready":
        assert before.status == "ready"
        assert after == before
    else:
        assert after.value is None
        assert after.reason


@pytest.mark.parametrize(
    "reply", ["not json", '{"unsupported": "x"}', "{}", '{"unsupported": [1]}']
)
async def test_unparseable_judge_reply_fails_closed(reply: str) -> None:
    verifier = ClaimVerifier(LLMClaimJudge(_StubLLM(reply)), enabled=True)
    plan = await verifier.tighten(_ready(), GOOD, CONTEXT)
    assert plan.status == "needs_user"
    assert plan.reason is not None
    assert "claim verifier" in plan.reason


async def test_disabled_llm_fails_closed_for_an_enabled_verifier() -> None:
    class _Off(_StubLLM):
        enabled = False

        async def complete(
            self, prompt: str, *, max_output_tokens: int | None = None
        ) -> LLMResponse:
            raise LLMDisabledError("off")

    plan = await ClaimVerifier(LLMClaimJudge(_Off("")), enabled=True).tighten(
        _ready(), GOOD, CONTEXT
    )
    assert plan.status == "needs_user"


async def test_llm_judge_reads_flagged_claims_and_fences_the_answer() -> None:
    llm = _StubLLM(json.dumps({"unsupported": ["led a team"]}))
    judge: ClaimJudge = LLMClaimJudge(llm)
    assert await judge.unsupported("I led a team.", "Built a ranker.") == ["led a team"]
    assert "UNTRUSTED" in llm.prompts[0]
    assert "I led a team." in llm.prompts[0]


async def test_llm_judge_with_clean_reply_flags_nothing() -> None:
    judge = LLMClaimJudge(_StubLLM('{"unsupported": []}'))
    assert await judge.unsupported("a", "b") == []


# ---- the judge goes through GatedLLMClient (FR-9, FR-10) ----


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    settings = Settings(_env_file=None, data_dir=tmp_path / "data")
    eng = ensure_cv_store(settings)
    migrate_cv_store(eng, settings)
    yield eng
    eng.dispose()


class _NoNames:
    name = "none"

    def detect(self, text: str) -> list[PiiSpan]:
        return []


def _gated(engine: Engine, provider: _StubLLM, *, flag: bool, model: bool = True) -> GatedLLMClient:
    return GatedLLMClient(
        provider,
        privacy=PrivacySettings(cloud_gemini_allow_redacted_cv_text=flag),
        gate=RedactionGate(Redactor([_NoNames()] if model else [])),
        guard=ConsentGuard(ConsentStore(engine), prompt=lambda _t: True),
        context=GateContext(
            identity=Identity(name="Marlowe Quill"), user_facts=UserFacts(), protected_terms=()
        ),
        interactive=True,
        budget=LLMBudget(max_calls=3, max_cost_usd=1.0),
        capture=PromptCapture(),
        now=lambda: datetime(2026, 12, 13, tzinfo=UTC),
    )


async def test_judge_prompt_passes_the_redaction_gate_and_consent(engine: Engine) -> None:
    provider = _StubLLM('{"unsupported": []}')
    provider.name = "gemini"
    client = _gated(engine, provider, flag=True)
    await ClaimVerifier(LLMClaimJudge(client), enabled=True).tighten(_ready(), GOOD, CONTEXT)
    assert len(provider.prompts) == 1
    assert client.report().llm_calls == 1


async def test_consent_refusal_propagates_and_sends_nothing(engine: Engine) -> None:
    provider = _StubLLM('{"unsupported": []}')
    provider.name = "gemini"
    verifier = ClaimVerifier(LLMClaimJudge(_gated(engine, provider, flag=False)), enabled=True)
    with pytest.raises(ConsentRefusedError):
        await verifier.tighten(_ready(), GOOD, CONTEXT)
    assert provider.prompts == []


def test_reply_model_rejects_extra_keys() -> None:
    from odyssean.apply.answers.claims import JudgeReply

    with pytest.raises(ValidationError):
        JudgeReply.model_validate({"unsupported": [], "approve": True})


async def test_redaction_gate_block_propagates_and_sends_nothing(engine: Engine) -> None:
    provider = _StubLLM('{"unsupported": []}')
    provider.name = "gemini"
    client = _gated(engine, provider, flag=True, model=False)
    with pytest.raises(GateBlockedError):
        await ClaimVerifier(LLMClaimJudge(client), enabled=True).tighten(_ready(), GOOD, CONTEXT)
    assert provider.prompts == []


async def test_draft_field_plan_applies_the_optional_verifier_after_the_floor() -> None:
    from odyssean.apply.answers.draft import draft_field_plan
    from odyssean.apply.models import FormField

    field = FormField(field_id="q", label="Why us?", kind="textarea")
    reply = GOOD.model_dump_json()
    plain = await draft_field_plan(_StubLLM(reply), field, CONTEXT)
    assert plain.status == "ready"
    strict = ClaimVerifier(_Judge(["x"]), enabled=True)
    tightened = await draft_field_plan(_StubLLM(reply), field, CONTEXT, claim_verifier=strict)
    assert tightened.status == "needs_user"
