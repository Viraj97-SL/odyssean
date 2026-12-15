"""One guarded LLM call that never raises for the expected refusals (C40, C55, C61).

The optional LLM stages (field proposer, judge, rephrase) all need the same mapping from what
can go wrong to a stage status: no provider or no consent is `skipped` (the user did not opt
in), a blocked gate, a reached cap or a provider failure is `degraded`. The reason is a fixed
phrase or an exception type, never a message, because messages can carry CV text (T-37).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from odyssean.llm.call_context import NO_PROMPT_HASH, prompt_scope
from odyssean.llm.protocol import LLMDisabledError, LLMError
from odyssean.privacy.consent import ConsentRefusedError
from odyssean.privacy.gate import GateBlockedError
from odyssean.privacy.llm import GatedLLMClient, LLMCapReachedError

CallStatus = Literal["ok", "skipped", "degraded"]


@dataclass(frozen=True)
class CallResult:
    """The answer text, or the status and reason for having none."""

    status: CallStatus
    text: str | None = None
    reason: str | None = None
    cost_usd: float = 0.0
    capped: bool = False  # the per-run call or cost cap stopped the call


def _refused(reason: str) -> CallResult:
    return CallResult("skipped", reason=reason)


def _degraded(reason: str) -> CallResult:
    return CallResult("degraded", reason=reason)


async def guarded_complete(
    client: GatedLLMClient,
    prompt: str,
    *,
    max_output_tokens: int | None = None,
    prompt_hash: str = NO_PROMPT_HASH,
) -> CallResult:
    """Send `prompt` through the gated client; map refusals and failures to a status.

    `prompt_hash` is the SHA-256 of the prompt file the text was rendered from; the `llm_call`
    recorder stores it with the call (FR-29).
    """
    try:
        with prompt_scope(prompt_hash):
            response = await client.complete(prompt, max_output_tokens=max_output_tokens)
    except LLMDisabledError:
        return _refused("no LLM provider is configured")
    except ConsentRefusedError as exc:
        return _refused(f"cloud use not allowed ({exc.reason})")
    except GateBlockedError as exc:
        return _degraded(f"redaction gate blocked the prompt ({exc.reason})")
    except LLMCapReachedError:
        return CallResult("degraded", reason="LLM call or cost cap reached", capped=True)
    except LLMError as exc:
        return _degraded(f"LLM call failed ({type(exc).__name__})")
    return CallResult("ok", text=response.text, cost_usd=response.cost_usd)
