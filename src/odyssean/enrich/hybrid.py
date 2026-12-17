"""Hybrid enrichment: rules decide, the LLM is asked only about what the rules cannot (FR-17).

A field is routed to the LLM when the rule value is the rules' own "don't know": role family
`other`, seniority `unknown`, or salary absent although the text holds a currency amount (a
currency marker followed by a digit) that the rules did not turn into a salary. Every other field
keeps its rule value, even when the LLM would answer differently. A posting with nothing routed
costs no call; otherwise one call is made and only the routed fields are taken from its answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from odyssean.domain.job import RoleFamily, SalarySource, Seniority
from odyssean.enrich.llm_enrich import EnrichOutcome, LLMEnricher, RuleValues
from odyssean.enrich.role_family import classify_role_family
from odyssean.enrich.salary import MAX_SCAN_CHARS, ExtractedSalary, extract_salary
from odyssean.enrich.seniority import classify_seniority

_CURRENCY_AMOUNT: Final = re.compile(r"(?:£|€|\$|\b(?:GBP|EUR|USD|CAD|AUD|CHF)\b)\s?\d", re.I)


@dataclass(frozen=True)
class Routing:
    """Which fields the rules left to the LLM."""

    role_family: bool
    seniority: bool
    salary: bool

    @property
    def any(self) -> bool:
        return self.role_family or self.seniority or self.salary


@dataclass(frozen=True)
class HybridOutcome:
    role_family: RoleFamily
    seniority: Seniority
    salary: ExtractedSalary
    routing: Routing
    cost_usd: float = 0.0
    called: bool = False


def salary_text(title: str, description: str) -> str:
    """The text the pipeline scans for pay (the same recipe as `enrich_job`)."""
    return f"{title}\n{description}"


def rule_values(title: str, description: str) -> RuleValues:
    """The deterministic enrichment of one posting, as the pipeline computes it."""
    return RuleValues(
        classify_role_family(title, description).family,
        classify_seniority(title, description).level,
        extract_salary(text=salary_text(title, description)),
    )


def route(rules: RuleValues, title: str, description: str) -> Routing:
    """The fields to send to the LLM, decided from the rule values and the text only."""
    scanned = salary_text(title, description)[:MAX_SCAN_CHARS]
    unparsed = rules.salary.source is SalarySource.NONE and bool(_CURRENCY_AMOUNT.search(scanned))
    return Routing(
        role_family=rules.role_family is RoleFamily.OTHER,
        seniority=rules.seniority is Seniority.UNKNOWN,
        salary=unparsed,
    )


def merge(rules: RuleValues, routing: Routing, answer: EnrichOutcome) -> HybridOutcome:
    """Rule values, with the LLM value for each routed field (the rule value if it fell back)."""
    return HybridOutcome(
        answer.role_family if routing.role_family else rules.role_family,
        answer.seniority if routing.seniority else rules.seniority,
        answer.salary if routing.salary else rules.salary,
        routing,
        cost_usd=answer.cost_usd,
        called=True,
    )


class HybridEnricher:
    """Rules first; one LLM call per posting that has at least one routed field."""

    def __init__(self, llm: LLMEnricher) -> None:
        self._llm = llm

    async def classify(self, title: str, description: str, rules: RuleValues) -> HybridOutcome:
        routing = route(rules, title, description)
        if not routing.any:
            return HybridOutcome(rules.role_family, rules.seniority, rules.salary, routing)
        answer = await self._llm.classify(title, description, rules)
        return merge(rules, routing, answer)
