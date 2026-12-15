"""Opt-in capture of prompt and response text on spans (SPEC-005 FR-26, NFR-10, T-59).

Off by default. The only way to turn it on is `ODYSSEAN_TRACE_CONTENT=redacted`, and even then
text reaches a span only after the redaction gate has released it. A gate that blocks or fails
drops the text and raises a counter; there is no unredacted mode and any other value of the
variable leaves capture off. The capture needs a gate and its context, so a caller that has none
cannot enable it by accident.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

from odyssean.observability import genai
from odyssean.privacy.gate import GateBlockedError, RedactionGate

if TYPE_CHECKING:
    from odyssean.privacy.llm import GateContext

logger = logging.getLogger("odyssean.observability")

CONTENT_ENV: Final = "ODYSSEAN_TRACE_CONTENT"
REDACTED_MODE: Final = "redacted"


class ContentCapture:
    """Builds the content attributes of a `chat` span, or nothing."""

    def __init__(
        self,
        environ: Mapping[str, str],
        gate: RedactionGate | None = None,
        context: GateContext | None = None,
    ) -> None:
        requested = environ.get(CONTENT_ENV, "")
        if requested and requested != REDACTED_MODE:
            logger.warning("unsupported %s value; trace content capture stays off", CONTENT_ENV)
        self._gate = gate
        self._context = context
        self.enabled = requested == REDACTED_MODE and gate is not None and context is not None
        self.dropped = 0

    def attributes(self, *, prompt: str, response: str) -> dict[str, str]:
        """The redacted content attributes, or `{}` when capture is off or redaction fails."""
        if not self.enabled:
            return {}
        released = [self._release(prompt), self._release(response)]
        if any(text is None for text in released):
            self.dropped += 1
            logger.warning("trace content dropped: the redaction gate did not release it")
            return {}
        return {
            genai.GEN_AI_INPUT_MESSAGES: _messages("user", released[0]),
            genai.GEN_AI_OUTPUT_MESSAGES: _messages("assistant", released[1]),
        }

    def _release(self, text: str) -> str | None:
        assert self._gate is not None  # noqa: S101  `enabled` implies a gate and a context
        assert self._context is not None  # noqa: S101
        try:
            return self._gate.prepare(
                text,
                self._context.identity,
                user_facts=self._context.user_facts,
                protected_terms=self._context.protected_terms,
            ).text
        except GateBlockedError:
            return None
        except Exception:  # noqa: BLE001 - fail closed on anything; the cause may hold the text
            return None


def _messages(role: str, text: str | None) -> str:
    return json.dumps([{"role": role, "content": text}])
