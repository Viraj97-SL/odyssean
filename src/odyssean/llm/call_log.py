"""The `llm_call` recorder in the client chain (SPEC-005 FR-29, NFR-3).

`CallLogClient` wraps any `LLMClient` and writes one row per call: provider, model, prompt hash,
token counts, cost, latency, whether the answer came from a recording, and the outcome. A row
never holds the prompt, the response or an exception message; a failed call keeps only the
exception class name. Recording is best effort: a sink that fails is logged and the call goes on.
It works with no tracing configured and with no opentelemetry module installed.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Engine, insert

from odyssean.llm.call_context import current_prompt_hash
from odyssean.llm.protocol import LLMClient, LLMResponse
from odyssean.observability import genai
from odyssean.observability.tracing import NoopTracer, Tracer
from odyssean.storage.eval_tables import llm_call

if TYPE_CHECKING:  # content imports the privacy layer, which imports the LLM factory
    from odyssean.observability.content import ContentCapture

logger = logging.getLogger("odyssean.llm")

Outcome = Literal["ok", "error"]
MS_PER_SECOND = 1000


class LlmCallRecord(BaseModel):
    """What is kept about one call. No field can hold prompt or response text."""

    model_config = ConfigDict(frozen=True)

    call_id: str
    provider: str
    model: str
    prompt_hash: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0)
    latency_ms: int = Field(ge=0)
    cache_hit: bool
    outcome: Outcome
    error_type: str | None = None
    created_at: datetime


class CallSink(Protocol):
    def record(self, call: LlmCallRecord) -> None: ...


class EvalStoreCallSink:
    """Writes rows to the eval store's `llm_call` table."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(self, call: LlmCallRecord) -> None:
        with self._engine.begin() as conn:
            conn.execute(insert(llm_call).values(**call.model_dump()))


@dataclass
class CallLogClient:
    """An `LLMClient` that records every call of `inner` through `sink`."""

    inner: LLMClient
    sink: CallSink
    model: str = "unknown"
    tracer: Tracer = field(default_factory=NoopTracer)
    content: ContentCapture | None = None
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    name: str = field(init=False)
    enabled: bool = field(init=False)

    def __post_init__(self) -> None:
        self.name = self.inner.name
        self.enabled = self.inner.enabled

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        started = time.perf_counter()
        replays = bool(getattr(self.inner, "replays", False))
        with genai.chat_span(
            self.tracer,
            provider=self.inner.name,
            model=self.model,
            prompt_hash=current_prompt_hash(),
            max_output_tokens=max_output_tokens,
        ) as chat:
            try:
                response = await self.inner.complete(prompt, max_output_tokens=max_output_tokens)
            except Exception as exc:
                self._record(started, None, type(exc).__name__, replays)
                raise
            chat.finish(response, cache_hit=replays)
            if self.content is not None:
                chat.add_content(self.content.attributes(prompt=prompt, response=response.text))
        self._record(started, response, None, replays)
        return response

    def _record(
        self, started: float, response: LLMResponse | None, error_type: str | None, replays: bool
    ) -> None:
        latency_ms = round((time.perf_counter() - started) * MS_PER_SECOND)
        status: Outcome = "ok" if response else "error"
        call = LlmCallRecord(
            call_id=uuid.uuid4().hex,
            provider=self.inner.name,
            model=self.model,
            prompt_hash=current_prompt_hash(),
            input_tokens=response.input_tokens if response else 0,
            output_tokens=response.output_tokens if response else 0,
            cost_usd=response.cost_usd if response else 0.0,
            latency_ms=latency_ms,
            cache_hit=replays,
            outcome=status,
            error_type=error_type,
            created_at=self.clock(),
        )
        try:
            self.sink.record(call)
        except Exception as exc:  # noqa: BLE001 - recording must never fail the call
            logger.warning("llm_call not recorded", extra={"error_type": type(exc).__name__})
