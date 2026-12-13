"""SPEC-004 FR-18: OpenTelemetry is a no-op unless configured, and records spans when it is."""

from __future__ import annotations

import sys

import pytest

from odyssean.observability.tracing import NoopTracer, OtelTracer, make_tracer

ENDPOINT = {"OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4318"}


def test_no_endpoint_means_a_noop_tracer_and_nothing_imported() -> None:
    """AC-20: without the endpoint, no opentelemetry module is loaded by make_tracer."""
    for name in [m for m in sys.modules if m.startswith("opentelemetry")]:
        del sys.modules[name]
    tracer = make_tracer({})
    assert isinstance(tracer, NoopTracer)
    with tracer.span("x", {"run_id": "r"}):
        pass
    tracer.shutdown()
    assert not [m for m in sys.modules if m.startswith("opentelemetry")]


def test_endpoint_without_the_extra_warns_and_falls_back(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.trace", None)  # makes the import fail
    tracer = make_tracer(ENDPOINT)
    assert isinstance(tracer, NoopTracer)
    assert "extra is missing" in caplog.text


def test_spans_carry_ids_and_nest() -> None:
    pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = OtelTracer(provider)
    with (
        tracer.span("odyssean.run", {"run_id": "r1"}),
        tracer.span("odyssean.source", {"run_id": "r1", "source": "alpha"}),
    ):
        pass
    tracer.shutdown()
    spans = {s.name: s for s in exporter.get_finished_spans()}
    assert spans["odyssean.source"].attributes == {"run_id": "r1", "source": "alpha"}
    assert spans["odyssean.source"].parent is not None
    assert spans["odyssean.source"].parent.span_id == spans["odyssean.run"].context.span_id


def test_make_tracer_builds_an_otlp_tracer_when_installed() -> None:
    pytest.importorskip("opentelemetry.exporter.otlp.proto.http.trace_exporter")
    tracer = make_tracer({**ENDPOINT, "OTEL_SERVICE_NAME": "odyssean-test"})
    assert isinstance(tracer, OtelTracer)
    tracer.shutdown()


def test_span_status_carries_the_error_type_but_never_the_message() -> None:
    """Review 3: the SDK would export exception text (SQL, DSN) as a span event."""
    pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = OtelTracer(provider)
    with pytest.raises(ValueError, match="hunter2"), tracer.span("odyssean.run"):
        raise ValueError("postgresql://user:hunter2@db/prod INSERT INTO raw_posting")
    [span] = exporter.get_finished_spans()
    assert span.events == ()
    assert span.status.description == "ValueError"
    assert "hunter2" not in str(span.to_json())
