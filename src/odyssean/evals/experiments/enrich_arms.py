"""The three EXP-020 arms over a labelled posting (FR-17): rules, llm and hybrid.

The rules are the shipped enrichment (`enrich.hybrid.rule_values`). The llm arm asks the
classifier about every posting; the hybrid asks only about the fields the router leaves to it.
Both go through the `Completer` protocol, so a recording client replays them offline. An arm
that needs an LLM and has no client is refused when it is built, not skipped.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Final, Protocol

from odyssean.domain.job import RoleFamily, Seniority, to_ai_ml_taxonomy
from odyssean.enrich.hybrid import HybridEnricher, rule_values
from odyssean.enrich.llm_enrich import (
    Completer,
    LLMEnricher,
    RuleValues,
    enrich_prompt_hash,
    short_prompt_hash,
)
from odyssean.enrich.salary import ExtractedSalary
from odyssean.evals.enrich_set import EnrichItem
from odyssean.llm.sync import run_sync

ENRICH_ARM_NAMES: Final = ("rules", "llm", "hybrid")
SHORT_ARM: Final = "llm-short"  # EXP-024
ENRICH_LLM_ARMS: Final = frozenset({"llm", "hybrid", SHORT_ARM})
EXPERIMENT_ARMS: Final = {
    "EXP-020": ENRICH_ARM_NAMES,
    "EXP-024": ("rules", SHORT_ARM),
}


class ArmUnavailableError(Exception):
    """An arm needs an LLM client and none was given."""


@dataclass(frozen=True)
class ItemResult:
    """One posting through one arm: the values it chose and what the LLM cost."""

    role_family: RoleFamily
    seniority: Seniority
    salary: ExtractedSalary
    cost_usd: float = 0.0
    calls: int = 0


class EnrichArm(Protocol):
    name: str

    def classify(self, item: EnrichItem, rules: RuleValues) -> ItemResult: ...

    @property
    def fallback_count(self) -> int: ...

    def models(self) -> dict[str, str]: ...

    def prompt_hashes(self) -> dict[str, str]: ...


def rules_for(item: EnrichItem) -> RuleValues:
    """The rule values in the taxonomy the labels were made in (rubric v1, eight families).

    SPEC-006 FR-20 added IT families to the classifier; the frozen labels call those postings
    `other`, so they are read as `other` here and every arm sees what it saw when it was frozen.
    """
    values = rule_values(item.title, item.text)
    return replace(values, role_family=to_ai_ml_taxonomy(values.role_family))


class RulesArm:
    name = "rules"
    fallback_count = 0

    def classify(self, item: EnrichItem, rules: RuleValues) -> ItemResult:
        return ItemResult(rules.role_family, rules.seniority, rules.salary)

    def models(self) -> dict[str, str]:
        return {}

    def prompt_hashes(self) -> dict[str, str]:
        return {}


class LLMArm:
    name = "llm"

    def __init__(self, client: Completer) -> None:
        self._client = client
        self._enricher = LLMEnricher(client)

    @property
    def fallback_count(self) -> int:
        return self._enricher.fallback_count

    def classify(self, item: EnrichItem, rules: RuleValues) -> ItemResult:
        out = run_sync(lambda: self._enricher.classify(item.title, item.text, rules))
        return ItemResult(out.role_family, out.seniority, out.salary, out.cost_usd, 1)

    def models(self) -> dict[str, str]:
        return {"llm": self._client.name}

    def prompt_hashes(self) -> dict[str, str]:
        return {"enrich_classify": enrich_prompt_hash()}


class ShortArm(LLMArm):
    """EXP-024: one call per posting, short input, role family and seniority only."""

    name = SHORT_ARM

    def __init__(self, client: Completer) -> None:
        self._client = client
        self._enricher = LLMEnricher(client, short=True)

    def prompt_hashes(self) -> dict[str, str]:
        return {"enrich_classify_short": short_prompt_hash()}


class HybridArm:
    name = "hybrid"

    def __init__(self, client: Completer) -> None:
        self._client = client
        self._enricher = LLMEnricher(client)
        self._hybrid = HybridEnricher(self._enricher)

    @property
    def fallback_count(self) -> int:
        return self._enricher.fallback_count

    def classify(self, item: EnrichItem, rules: RuleValues) -> ItemResult:
        out = run_sync(lambda: self._hybrid.classify(item.title, item.text, rules))
        return ItemResult(
            out.role_family, out.seniority, out.salary, out.cost_usd, 1 if out.called else 0
        )

    def models(self) -> dict[str, str]:
        return {"llm": self._client.name}

    def prompt_hashes(self) -> dict[str, str]:
        return {"enrich_classify": enrich_prompt_hash()}


def build_enrich_arm(name: str, client: Completer | None) -> EnrichArm:
    """The arm `name`; raises `KeyError` for an unknown name, `ArmUnavailableError` w/o a client."""
    known = (*ENRICH_ARM_NAMES, SHORT_ARM)
    if name not in known:
        raise KeyError(f"unknown arm {name!r}; known: {', '.join(known)}")
    if name == "rules":
        return RulesArm()
    if client is None:
        raise ArmUnavailableError(f"{name}: no LLM client configured (replay or live guard)")
    if name == SHORT_ARM:
        return ShortArm(client)
    return LLMArm(client) if name == "llm" else HybridArm(client)
