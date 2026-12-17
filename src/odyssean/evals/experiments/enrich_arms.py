"""The three EXP-020 arms over a labelled posting (FR-17): rules, llm and hybrid.

The rules are the shipped enrichment (`enrich.hybrid.rule_values`). The llm arm asks the
classifier about every posting; the hybrid asks only about the fields the router leaves to it.
Both go through the `Completer` protocol, so a recording client replays them offline. An arm
that needs an LLM and has no client is refused when it is built, not skipped.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Protocol

from odyssean.domain.job import RoleFamily, Seniority
from odyssean.enrich.hybrid import HybridEnricher, rule_values
from odyssean.enrich.llm_enrich import Completer, LLMEnricher, RuleValues, enrich_prompt_hash
from odyssean.enrich.salary import ExtractedSalary
from odyssean.evals.enrich_set import EnrichItem
from odyssean.llm.sync import run_sync

ENRICH_ARM_NAMES: Final = ("rules", "llm", "hybrid")
ENRICH_LLM_ARMS: Final = frozenset({"llm", "hybrid"})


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
    return rule_values(item.title, item.text)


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
    if name not in ENRICH_ARM_NAMES:
        raise KeyError(f"unknown arm {name!r}; known: {', '.join(ENRICH_ARM_NAMES)}")
    if name == "rules":
        return RulesArm()
    if client is None:
        raise ArmUnavailableError(f"{name}: no LLM client configured (replay or live guard)")
    return LLMArm(client) if name == "llm" else HybridArm(client)
