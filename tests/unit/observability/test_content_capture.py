"""FR-26, NFR-3, NFR-10, T-59 (AC-26): content stays off spans, logs, rows and recordings.

Canaries sit in the prompt and the response. Without `ODYSSEAN_TRACE_CONTENT=redacted` none may
appear in any artefact; with it, only gate-released text may; a gate that fails drops the text
and raises a counter; no value of the variable exports unredacted text.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest
from span_fakes import FakeTracer

from odyssean.llm.call_log import CallLogClient, LlmCallRecord
from odyssean.llm.protocol import LLMResponse
from odyssean.llm.recording import RecordingClient, RecordingStore
from odyssean.observability import genai
from odyssean.observability.content import CONTENT_ENV, ContentCapture
from odyssean.privacy.gate import RedactionGate
from odyssean.privacy.llm import GateContext
from odyssean.privacy.redaction import Redactor
from odyssean.profile.models import Identity, UserFacts

EMAIL = "canary.person@example.org"
PROMPT = f"Summarise the CV of {EMAIL} for the role"
ANSWER_CANARY = "CANARY-ANSWER-4410"
CONTEXT = GateContext(identity=Identity(), user_facts=UserFacts())


class _Sink:
    def __init__(self) -> None:
        self.rows: list[LlmCallRecord] = []

    def record(self, call: LlmCallRecord) -> None:
        self.rows.append(call)


class _Inner:
    name = "gemini"
    enabled = True

    async def complete(self, prompt: str, *, max_output_tokens: int | None = None) -> LLMResponse:
        return LLMResponse(text=f"reply {ANSWER_CANARY} {EMAIL}", input_tokens=3, output_tokens=4)


class _BrokenRedactor(Redactor):
    def redact(self, text, *, protected_terms=()):  # type: ignore[no-untyped-def]
        raise RuntimeError(f"detector crashed on {text}")


def _capture(env: dict[str, str], redactor: Redactor | None = None) -> ContentCapture:
    gate = RedactionGate(redactor or Redactor(), require_model_detector=False)
    return ContentCapture(env, gate, CONTEXT)


def _call(capture: ContentCapture | None) -> tuple[FakeTracer, _Sink]:
    tracer, sink = FakeTracer(), _Sink()
    client = CallLogClient(
        inner=_Inner(), sink=sink, model="m", tracer=tracer, content=capture,
        clock=lambda: datetime.now(UTC),
    )  # fmt: skip
    asyncio.run(client.complete(PROMPT))
    return tracer, sink


def test_off_by_default_redacted_only(caplog: pytest.LogCaptureFixture, tmp_path: Path) -> None:
    """FR-26: no flag, no content anywhere (spans, rows, logs, recordings); flag, redacted only."""
    caplog.set_level(logging.DEBUG)
    tracer, sink = _call(_capture({}))
    store = RecordingStore(tmp_path / "rec")
    recorder = RecordingClient(
        store=store, provider="gemini", model="m", mode="record", inner=_Inner()
    )
    asyncio.run(recorder.complete(PROMPT))
    artefacts = repr([s.attributes for s in tracer.spans]) + repr(sink.rows) + caplog.text
    assert EMAIL not in artefacts
    assert ANSWER_CANARY not in artefacts
    [span] = tracer.spans
    assert genai.GEN_AI_INPUT_MESSAGES not in span.attributes
    assert genai.GEN_AI_OUTPUT_MESSAGES not in span.attributes
    recorded = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "rec").glob("*.json"))
    assert PROMPT not in recorded  # a recording keeps the input hash, never the prompt

    tracer, _ = _call(_capture({CONTENT_ENV: "redacted"}))
    [span] = tracer.spans
    shown = str(span.attributes[genai.GEN_AI_INPUT_MESSAGES]) + str(
        span.attributes[genai.GEN_AI_OUTPUT_MESSAGES]
    )
    assert EMAIL not in shown  # the gate replaced the identifier
    assert "Summarise the CV of" in shown
    assert ANSWER_CANARY in shown  # non-identifying text passes the gate


@pytest.mark.parametrize("value", ["unredacted", "raw", "full", "true", "1", "REDACTED"])
def test_no_other_mode_exports_content(value: str, caplog: pytest.LogCaptureFixture) -> None:
    """FR-26: there is no unredacted mode; any value but `redacted` leaves capture off."""
    tracer, _ = _call(_capture({CONTENT_ENV: value}))
    [span] = tracer.spans
    assert genai.GEN_AI_INPUT_MESSAGES not in span.attributes
    assert EMAIL not in repr(span.attributes)
    assert "stays off" in caplog.text


def test_redaction_failure_drops_content_and_counts() -> None:
    """AC-26: with the flag but redaction failing, the content is dropped and a counter rises."""
    capture = _capture({CONTENT_ENV: "redacted"}, _BrokenRedactor())
    tracer, _ = _call(capture)
    [span] = tracer.spans
    assert genai.GEN_AI_INPUT_MESSAGES not in span.attributes
    assert genai.GEN_AI_OUTPUT_MESSAGES not in span.attributes
    assert capture.dropped == 1
    assert EMAIL not in repr(span.attributes)


def test_flag_without_a_gate_cannot_enable_capture() -> None:
    capture = ContentCapture({CONTENT_ENV: "redacted"})
    assert not capture.enabled
    assert capture.attributes(prompt=PROMPT, response="x") == {}
