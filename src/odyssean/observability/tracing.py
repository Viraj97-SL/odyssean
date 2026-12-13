"""Optional OpenTelemetry spans for run, source and stage (SPEC-004 FR-18).

Off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set *and* the `otel` extra is installed; otherwise
`make_tracer` returns a no-op and imports nothing from `opentelemetry`. The OTLP exporter reads
its endpoint and headers from the standard environment variables itself, so no secret passes
through this code. Span attributes are ids, statuses and counts only.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from typing import Any, Final, Protocol

logger = logging.getLogger("odyssean.observability")

ENDPOINT_ENV: Final = "OTEL_EXPORTER_OTLP_ENDPOINT"
SERVICE_NAME_ENV: Final = "OTEL_SERVICE_NAME"
DEFAULT_SERVICE_NAME: Final = "odyssean"
Attributes = Mapping[str, str | int | float | bool]


class Tracer(Protocol):
    """What the runner needs from a tracer."""

    def span(self, name: str, attributes: Attributes | None = None) -> AbstractContextManager[Any]:
        """A context manager that wraps the block in a span."""
        ...

    def shutdown(self) -> None:
        """Flush and stop exporting (a short-lived process must call this before exiting)."""
        ...


class NoopTracer:
    """The default: spans cost nothing and nothing is imported."""

    def span(self, name: str, attributes: Attributes | None = None) -> AbstractContextManager[Any]:
        return nullcontext()

    def shutdown(self) -> None:
        return None


class OtelTracer:
    """Wraps an OpenTelemetry `TracerProvider`."""

    def __init__(self, provider: Any) -> None:
        from opentelemetry.trace import Status, StatusCode

        self._provider = provider
        self._tracer = provider.get_tracer("odyssean")
        self._error = (Status, StatusCode.ERROR)

    @contextmanager
    def span(self, name: str, attributes: Attributes | None = None) -> Iterator[Any]:
        # The SDK would otherwise record the exception's text (SQL, parameters, a DSN) as a span
        # event, bypassing the log redactor. We set the status ourselves, with the type only.
        status, error = self._error
        with self._tracer.start_as_current_span(
            name,
            attributes=dict(attributes or {}),
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                yield span
            except BaseException as exc:
                span.set_status(status(error, type(exc).__name__))
                raise

    def shutdown(self) -> None:
        try:
            self._provider.force_flush()
            self._provider.shutdown()
        except Exception as exc:  # noqa: BLE001 - telemetry must never fail the run
            logger.warning("tracing shutdown failed", extra={"error_type": type(exc).__name__})


def make_tracer(environ: Mapping[str, str]) -> Tracer:
    """An OTLP tracer when configured and installed, else the no-op."""
    if not environ.get(ENDPOINT_ENV):
        return NoopTracer()
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        logger.warning(
            "OTEL_EXPORTER_OTLP_ENDPOINT is set but the extra is missing; "
            "install it with `uv sync --extra otel`. Tracing is off."
        )
        return NoopTracer()
    resource = Resource.create(
        {"service.name": environ.get(SERVICE_NAME_ENV, DEFAULT_SERVICE_NAME)}
    )
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    return OtelTracer(provider)
