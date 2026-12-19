"""LLM enrichment classifier with a schema gate and a rule fallback (FR-18, NFR-5, T-60).

One call classifies role family, seniority and salary of a posting. The answer must be one JSON
object that validates against `EnrichAnswer`, whose enums are the repository's own role-family
and seniority values. Anything else (no JSON, a value outside the enums, an empty answer, a
failed call) returns the rule values unchanged and increments a fallback counter by reason; the
model's free text is never used. Only stripped text goes out, inside the fenced untrusted block.
A missing recording is not a fallback: replay must stop the run rather than look like a result.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from odyssean.domain.job import RoleFamily, SalaryPeriod, SalarySource, Seniority
from odyssean.enrich.salary import NO_SALARY, ExtractedSalary
from odyssean.llm.protocol import LLMError, LLMResponse
from odyssean.llm.recording import RecordingMissError
from odyssean.llm.structured import StructuredOutputError, parse_structured
from odyssean.pii.strip import strip_pii
from odyssean.privacy.fence import SECURITY_NOTICE, data_block
from odyssean.prompts.loader import load_prompt

PROMPT_NAME: Final = "enrich_classify"
PROMPT_VERSION: Final = 1
# Thinking models (Gemini 3.x) spend output tokens on thinking before the JSON answer; at 150
# most answers would be cut off and fall back to the rules, so the llm arm would measure nothing.
MAX_OUTPUT_TOKENS: Final = 1024
SHORT_PROMPT_NAME: Final = "enrich_classify_short"
SHORT_MAX_OUTPUT_TOKENS: Final = 400
SHORT_DESCRIPTION_CHARS: Final = 400  # EXP-024: the start of the description is what is sent
FALLBACK_INVALID: Final = "invalid_answer"
FALLBACK_EMPTY: Final = "empty_answer"
FALLBACK_CALL_FAILED: Final = "call_failed"


class Completer(Protocol):
    """The part of `LLMClient` the classifier uses (read-only `name`, so recorders fit)."""

    @property
    def name(self) -> str: ...

    async def complete(
        self, prompt: str, *, max_output_tokens: int | None = None
    ) -> LLMResponse: ...


class SalaryAnswer(BaseModel):
    """The salary part of the answer; consistent the same way a human salary label is."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    stated: bool
    min: Decimal | None = Field(default=None, ge=0)
    max: Decimal | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    period: Literal["year", "month", "day", "hour"] | None = None

    @model_validator(mode="after")
    def _consistent(self) -> SalaryAnswer:
        figures = (self.min, self.max, self.currency, self.period)
        if not self.stated:
            if any(v is not None for v in figures):
                raise ValueError("a salary that is not stated carries no figures")
            return self
        if self.min is None and self.max is None:
            raise ValueError("a stated salary needs a minimum or a maximum")
        if self.currency is None or self.period is None:
            raise ValueError("a stated salary needs a currency and a period")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("salary minimum is above the maximum")
        return self


class EnrichAnswer(BaseModel):
    """The only shape the classifier may answer with; enums are closed."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role_family: RoleFamily
    seniority: Seniority
    salary: SalaryAnswer


class ShortAnswer(BaseModel):
    """EXP-024: role family and seniority only; salary stays with the rules."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role_family: RoleFamily
    seniority: Seniority


@dataclass(frozen=True)
class RuleValues:
    """What the deterministic rules decided; the fallback when the LLM answer cannot be used."""

    role_family: RoleFamily
    seniority: Seniority
    salary: ExtractedSalary


@dataclass(frozen=True)
class EnrichOutcome:
    """The values to use, whether they came from the rules, and what the call cost."""

    role_family: RoleFamily
    seniority: Seniority
    salary: ExtractedSalary
    fell_back: bool
    cost_usd: float = 0.0


def _salary_from(answer: SalaryAnswer) -> ExtractedSalary:
    if not answer.stated or answer.period is None:
        return NO_SALARY
    return ExtractedSalary(
        answer.min, answer.max, answer.currency, SalaryPeriod(answer.period), SalarySource.TEXT
    )


def build_enrich_prompt(title: str, description: str) -> str:
    """The prompt for one posting: PII stripped, then fenced as untrusted data."""
    payload = {"title": strip_pii(title).text, "description": strip_pii(description).text}
    template = load_prompt(PROMPT_NAME, PROMPT_VERSION).text
    return template.replace("{notice}", SECURITY_NOTICE).replace("{data}", data_block(payload))


def enrich_prompt_hash() -> str:
    return load_prompt(PROMPT_NAME, PROMPT_VERSION).sha256


def build_short_prompt(title: str, description: str) -> str:
    """EXP-024 prompt: title and the first characters of the description, PII stripped, fenced."""
    payload = {
        "title": strip_pii(title).text,
        "description": strip_pii(description[:SHORT_DESCRIPTION_CHARS]).text,
    }
    template = load_prompt(SHORT_PROMPT_NAME, PROMPT_VERSION).text
    return template.replace("{notice}", SECURITY_NOTICE).replace("{data}", data_block(payload))


def short_prompt_hash() -> str:
    return load_prompt(SHORT_PROMPT_NAME, PROMPT_VERSION).sha256


class LLMEnricher:
    """Classify postings through any `LLMClient` (a recording client in tests and evals)."""

    def __init__(self, client: Completer, *, short: bool = False) -> None:
        self._client = client
        self._short = short
        self.fallbacks: Counter[str] = Counter()
        self.calls = 0

    @property
    def fallback_count(self) -> int:
        return sum(self.fallbacks.values())

    async def classify(self, title: str, description: str, rules: RuleValues) -> EnrichOutcome:
        if self._short:
            prompt, limit = build_short_prompt(title, description), SHORT_MAX_OUTPUT_TOKENS
        else:
            prompt, limit = build_enrich_prompt(title, description), MAX_OUTPUT_TOKENS
        try:
            response = await self._client.complete(prompt, max_output_tokens=limit)
        except RecordingMissError:
            raise
        except LLMError:
            return self._fallback(rules, FALLBACK_CALL_FAILED, 0.0)
        self.calls += 1
        if not response.text.strip():
            return self._fallback(rules, FALLBACK_EMPTY, response.cost_usd)
        if self._short:
            return self._short_outcome(response, rules)
        try:
            answer = parse_structured(response.text, EnrichAnswer)
        except StructuredOutputError:
            return self._fallback(rules, FALLBACK_INVALID, response.cost_usd)
        return EnrichOutcome(
            answer.role_family,
            answer.seniority,
            _salary_from(answer.salary),
            fell_back=False,
            cost_usd=response.cost_usd,
        )

    def _short_outcome(self, response: LLMResponse, rules: RuleValues) -> EnrichOutcome:
        try:
            short = parse_structured(response.text, ShortAnswer)
        except StructuredOutputError:
            return self._fallback(rules, FALLBACK_INVALID, response.cost_usd)
        return EnrichOutcome(
            short.role_family,
            short.seniority,
            rules.salary,
            fell_back=False,
            cost_usd=response.cost_usd,
        )

    def _fallback(self, rules: RuleValues, reason: str, cost_usd: float) -> EnrichOutcome:
        self.fallbacks[reason] += 1
        return EnrichOutcome(
            rules.role_family, rules.seniority, rules.salary, fell_back=True, cost_usd=cost_usd
        )
