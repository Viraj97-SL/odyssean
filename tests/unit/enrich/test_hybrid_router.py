"""FR-17, AC-17: the hybrid sends only uncertain fields to the LLM and keeps the other rules."""

import asyncio
import json

from odyssean.domain.job import RoleFamily, SalarySource, Seniority
from odyssean.enrich.hybrid import HybridEnricher, HybridOutcome, route, rule_values
from odyssean.enrich.llm_enrich import LLMEnricher
from odyssean.llm.protocol import LLMResponse

LLM_SAYS = {
    "role_family": "research",
    "seniority": "junior",
    "salary": {"stated": True, "min": 50000, "max": 50000, "currency": "GBP", "period": "year"},
}


class _Client:
    name = "fake"
    enabled = True

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        self.calls += 1
        return LLMResponse(text=json.dumps(LLM_SAYS), cost_usd=0.002)


def _run(title: str, description: str) -> tuple[HybridOutcome, int]:
    client = _Client()
    hybrid = HybridEnricher(LLMEnricher(client))
    rules = rule_values(title, description)
    return asyncio.run(hybrid.classify(title, description, rules)), client.calls


def test_routes_only_uncertain_cases() -> None:
    """FR-17: `other`, `unknown` and an unparsed currency amount route; everything else stays."""
    confident, calls = _run("Senior Machine Learning Engineer", "Pay £70,000 per annum.")
    assert not confident.routing.any
    assert calls == 0
    assert confident.cost_usd == 0.0
    assert (confident.role_family, confident.seniority) == (
        RoleFamily.ML_ENGINEER,
        Seniority.SENIOR,
    )

    role_only, calls = _run("Senior Account Manager", "Sell things.")
    assert (role_only.routing.role_family, role_only.routing.seniority) == (True, False)
    assert role_only.routing.salary is False
    assert calls == 1
    assert role_only.role_family is RoleFamily.RESEARCH  # LLM value for the routed field
    assert role_only.seniority is Seniority.SENIOR  # rule value kept, LLM said junior

    level_only, calls = _run("Data Scientist", "Model things.")
    assert (level_only.routing.role_family, level_only.routing.seniority) == (False, True)
    assert level_only.role_family is RoleFamily.DATA_SCIENTIST
    assert level_only.seniority is Seniority.JUNIOR
    assert level_only.salary.source is SalarySource.NONE  # not routed, LLM salary ignored
    assert calls == 1


def test_unparsed_currency_amount_routes_salary_only() -> None:
    """FR-17: a currency amount the rules do not parse routes salary; a parsed one does not."""
    text = "Senior Data Scientist"
    unparsed = rule_values(text, "Annual bonus £5,000 on top.")
    assert unparsed.salary.source is SalarySource.NONE
    assert route(unparsed, text, "Annual bonus £5,000 on top.").salary
    parsed = rule_values(text, "Salary £60,000 - £70,000 per annum.")
    assert parsed.salary.source is SalarySource.TEXT
    assert not route(parsed, text, "Salary £60,000 - £70,000 per annum.").salary
    nothing = rule_values(text, "Competitive salary, 25 days holiday.")
    assert not route(nothing, text, "Competitive salary, 25 days holiday.").salary

    outcome, calls = _run(text, "Annual bonus £5,000 on top.")
    assert calls == 1
    assert outcome.salary.minimum == 50000  # LLM salary taken for the routed field
    assert outcome.role_family is RoleFamily.DATA_SCIENTIST  # rule kept


def test_fallback_keeps_rule_values_for_routed_fields() -> None:
    """FR-17, FR-18: an unusable LLM answer leaves a routed field at its rule value."""

    class _Bad(_Client):
        async def complete(
            self, prompt: str, *, max_output_tokens: int | None = None
        ) -> LLMResponse:
            return LLMResponse(text="nope")

    llm = LLMEnricher(_Bad())
    hybrid = HybridEnricher(llm)
    rules = rule_values("Account Manager", "Sell.")
    outcome = asyncio.run(hybrid.classify("Account Manager", "Sell.", rules))
    assert (outcome.role_family, outcome.seniority) == (RoleFamily.OTHER, Seniority.UNKNOWN)
    assert llm.fallback_count == 1
