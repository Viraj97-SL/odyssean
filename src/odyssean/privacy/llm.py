"""`GatedLLMClient` (C37, FR-9, FR-10, FR-11, NFR-5): the only way CV-derived text reaches a model.

Every `complete` call runs, in order: a disabled check (the default `NullLLM` raises
`LLMDisabledError` before anything else), the consent guard (config flag AND consent record,
skipped only for a caller-declared local endpoint), the redaction gate (fail closed, also blocks
user facts), prompt capture of the exact payload, then the budgeted provider call. The whole
prompt is treated as CV-derived, so there is no unredacted path. A provider cannot declare
itself local: `build_gated_llm` decides from `privacy.local_llm_declared` plus a loopback host.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlparse

from sqlalchemy import Engine

from odyssean.config.settings import LOOPBACK_HOSTS, PrivacySettings, Settings
from odyssean.llm.accounting import BudgetedLLM, LLMBudget, UsageReport
from odyssean.llm.factory import build_llm_client
from odyssean.llm.protocol import LLMClient, LLMDisabledError, LLMError, LLMResponse
from odyssean.privacy.consent import ConsentGuard, ConsentStore, ConsentText, cloud_flag_allows
from odyssean.privacy.gate import RedactionGate
from odyssean.profile.models import Identity, UserFacts


class LLMCapReachedError(LLMError):
    """The per-run call or cost cap is reached; the caller falls back deterministically."""


@dataclass(frozen=True)
class GateContext:
    """What the gate must keep out of a prompt and what it must keep in."""

    identity: Identity
    user_facts: UserFacts
    protected_terms: tuple[str, ...] = ()


@dataclass
class PromptCapture:
    """Exact payloads that were (or would be) sent, kept in memory for tests and `preview`."""

    prompts: list[str] = field(default_factory=list)

    def add(self, prompt: str) -> None:
        self.prompts.append(prompt)


class GatedLLMClient:
    """An `LLMClient` that cannot send CV-derived text unredacted or without consent."""

    def __init__(
        self,
        inner: LLMClient,
        *,
        privacy: PrivacySettings,
        gate: RedactionGate,
        guard: ConsentGuard,
        context: GateContext,
        interactive: bool,
        budget: LLMBudget,
        local: bool = False,
        capture: PromptCapture | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._inner = inner
        self._privacy = privacy
        self._gate = gate
        self._guard = guard
        self._context = context
        self._interactive = interactive
        self._local = local
        self._capture = capture
        self._now = now
        self._budgeted = BudgetedLLM(inner, budget)

    @property
    def name(self) -> str:
        return self._inner.name

    @property
    def enabled(self) -> bool:
        return self._inner.enabled

    @property
    def is_local(self) -> bool:
        return self._local

    def report(self) -> UsageReport:
        return self._budgeted.report()

    def require_consent(self) -> None:
        """Raise `ConsentRefusedError` unless a cloud call is allowed now; builds no payload.

        Lets a caller refuse up front (exit code 3) instead of failing on the first call. A local
        endpoint and a disabled client need no consent.
        """
        if self._local or not self._inner.enabled:
            return
        self._guard.require(
            self._inner.name,
            flag_allows=cloud_flag_allows(self._privacy, self._inner.name),
            interactive=self._interactive,
            now=self._now(),
        )

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        if not self._inner.enabled:
            raise LLMDisabledError("no LLM provider is configured; use the deterministic path")
        self.require_consent()
        prepared = self._gate.prepare(
            prompt,
            self._context.identity,
            user_facts=self._context.user_facts,
            protected_terms=self._context.protected_terms,
            local=self._local,
        )
        if self._capture is not None:
            self._capture.add(prepared.text)
        response = await self._budgeted.try_complete(
            prepared.text, max_output_tokens=max_output_tokens
        )
        if response is None:
            raise LLMCapReachedError("the per-run LLM call or cost cap is reached")
        return response


def _is_declared_local(settings: Settings) -> bool:
    """Local only if the user declared it AND the endpoint is a loopback host (FR-10)."""
    if not settings.privacy.local_llm_declared or settings.llm.provider != "openai":
        return False
    host = urlparse(settings.llm.base_url or "").hostname
    return host in LOOPBACK_HOSTS


def build_gated_llm(
    settings: Settings,
    *,
    engine: Engine,
    gate: RedactionGate,
    context: GateContext,
    prompt: Callable[[ConsentText], bool],
    interactive: bool,
    capture: PromptCapture | None = None,
) -> GatedLLMClient:
    """The configured client wrapped in the gate. Default: `NullLLM`, no adapter, no calls."""
    return GatedLLMClient(
        build_llm_client(settings.llm),
        privacy=settings.privacy,
        gate=gate,
        guard=ConsentGuard(ConsentStore(engine), prompt=prompt),
        context=context,
        interactive=interactive,
        budget=LLMBudget(
            max_calls=settings.llm.max_calls_per_run, max_cost_usd=settings.llm.max_cost_usd_per_run
        ),
        local=_is_declared_local(settings),
        capture=capture,
    )
