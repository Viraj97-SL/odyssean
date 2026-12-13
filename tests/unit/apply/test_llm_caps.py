"""FR-19, NFR-5 (AC-19), T-51: per-form LLM call and token caps end in `needs_user: cost_cap`."""

import json

from odyssean.apply.answers.caps import FormLLMCaps, draft_form
from odyssean.apply.answers.context import AnswerContext, ContextSnippet
from odyssean.apply.models import FormField
from odyssean.llm.protocol import LLMResponse

CONTEXT = AnswerContext(
    (ContextSnippet("role:0", "ML Engineer at Northwind (2021-03 to present)"),), ""
)
REPLY = json.dumps(
    {
        "value": "I worked as an ML Engineer at Northwind.",
        "citations": [{"kind": "profile_field", "field_id": "role:0"}],
        "confidence": 0.8,
        "abstain": False,
        "reason": None,
    }
)


class _Stub:
    enabled = True
    name = "stub"

    def __init__(self, tokens_per_call: int = 10) -> None:
        self.calls = 0
        self.tokens = tokens_per_call

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.calls += 1
        return LLMResponse(text=REPLY, input_tokens=self.tokens, output_tokens=0)


def _fields(count: int) -> list[FormField]:
    return [
        FormField(field_id=f"q{i}", label=f"Question {i}", kind="textarea") for i in range(count)
    ]


async def test_ten_calls_five_cost_cap() -> None:
    """AC-19: 15 free-text questions with a cap of 10 -> 10 calls, 5 `cost_cap` fields."""
    stub = _Stub()
    plans = await draft_form(
        stub, _fields(15), CONTEXT, FormLLMCaps(max_calls=10, max_tokens=1_000_000)
    )
    assert stub.calls == 10
    assert [p.status for p in plans[:10]] == ["ready"] * 10
    capped = plans[10:]
    assert len(capped) == 5
    assert {(p.status, p.reason) for p in capped} == {("needs_user", "cost_cap")}
    assert [p.field_id for p in plans] == [f"q{i}" for i in range(15)]


async def test_token_cap_stops_before_exceeding_limit() -> None:
    """AC-19: the token cap stops the run; a call that could pass the cap is not started."""
    stub = _Stub(tokens_per_call=400)
    caps = FormLLMCaps(max_calls=10, max_tokens=1_500)
    plans = await draft_form(stub, _fields(6), CONTEXT, caps)
    assert 0 < stub.calls < 6
    assert stub.calls * 400 <= caps.max_tokens
    assert all(p.reason == "cost_cap" for p in plans[stub.calls :])


async def test_zero_call_cap_calls_nothing() -> None:
    stub = _Stub()
    plans = await draft_form(stub, _fields(2), CONTEXT, FormLLMCaps(max_calls=0, max_tokens=10))
    assert stub.calls == 0
    assert {p.reason for p in plans} == {"cost_cap"}


async def test_disabled_llm_keeps_its_own_reason() -> None:
    stub = _Stub()
    stub.enabled = False
    plans = await draft_form(stub, _fields(2), CONTEXT, FormLLMCaps(max_calls=10, max_tokens=999))
    assert {p.reason for p in plans} == {"llm_disabled"}
